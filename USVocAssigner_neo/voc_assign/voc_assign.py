# [vocassign/voc_assign.py] ratio-only baseline 및 영상/거리/각도 최종 판정
# 결과 1개는 USVEvent 1개에 대응한다(채널마다 중복 결과를 만들지 않는다).
# 검증 전 거리/각도 보정은 절대 '정확도 상승'을 보장하지 않는다.
# 유효 좌표, 실측 마이크 위치, pixel-to-meter 보정, tracking anchor가
# 하나라도 없으면 안전하게 ratio-only 결과로 fallback한다.
from dataclasses import dataclass, field, replace
import numpy as np
import pandas as pd

from audio.aud_process import event_level
from .ratio_calc import correct_channel_levels, rank_levels
from .ratio_corr import compare_candidate, GeometryConfig
from .aud_vid_sync import SyncConfig


@dataclass
class AssignmentResult:
    event: object
    channel_id: str | None
    margin_db: float
    levels_db: dict
    reason: str
    mouse_id: str | None = None
    method: str = "ratio-only"
    candidate_errors_db: dict = field(default_factory=dict)


def ratio_only_assignment(audio_dataset, events, min_margin_db=0.1,
                          n_fft=1024, hop_length=256,
                          recording_bias_db=None):
    """채널별 동일 시간 구간의 상대 레벨을 비교하는 기준 알고리즘."""
    if len(audio_dataset) < 2:
        raise ValueError("Need at least two audio channels.")
    if len({a.channel_id for a in audio_dataset}) != len(audio_dataset):
        raise ValueError("Channel IDs must be unique.")
    if len({a.sr for a in audio_dataset}) != 1:
        raise ValueError("Sample rates must match (resampling not implemented).")
    results = []
    for event in events:
        # 모든 채널에서 동일한 시간 범위를 측정한다.
        raw_levels = {a.channel_id: event_level(a, event, n_fft, hop_length)
                      if event.offset_s <= a.duration_s else float("nan")
                      for a in audio_dataset}
        levels = correct_channel_levels(raw_levels, recording_bias_db)
        ranked, margin = rank_levels(levels)
        accepted = bool(len(ranked) >= 2 and
                        np.isfinite(margin) and margin >= min_margin_db)
        channel = ranked[0][0] if accepted else None
        # 리포트/CSV에 실제 dB 비교값과 기각 이유를 남겨 threshold 문제인지
        # 시간·주파수 창에서 유효한 STFT가 없는 문제인지 구분할 수 있도록 한다.
        if len(ranked) < 2:
            reason = (
                "unassigned: fewer than 2 valid channel levels; "
                "check event timing, sampling rate, frequency limits, FFT length"
            )
        elif accepted:
            reason = (
                f"assigned {ranked[0][0]}: level gap={margin:.2f} dB "
                f">= minimum {min_margin_db:.2f} dB"
            )
        else:
            reason = (
                f"unassigned: level gap={margin:.2f} dB "
                f"< minimum {min_margin_db:.2f} dB"
            )
        results.append(AssignmentResult(event, channel, margin, levels, reason))
    return results


def _nearest_frame_rows(tracking_df, target_video_s, tolerance_s=0.06):
    """USV 중심 시각과 가장 가까운 비디오 프레임을 반환."""
    if tracking_df is None or tracking_df.empty:
        return None
    times = tracking_df["time_video_s"].dropna()
    if times.empty:
        return None
    nearest = (times - target_video_s).abs().idxmin()
    nearest_frame = int(tracking_df.loc[nearest, "frame_idx"])
    frame_rows = tracking_df[tracking_df.frame_idx == nearest_frame]
    actual_time = float(tracking_df.loc[nearest, "time_video_s"])
    return frame_rows if abs(actual_time - target_video_s) <= tolerance_s else None


def geometry_assignment(baseline_results, tracking_df, anchor_mapping,
                        geometry: GeometryConfig, sync: SyncConfig,
                        max_frame_gap_s=0.06):
    """마이크 배열 관측 패턴과 각 후보 마우스의 거리·방향 모델을 비교."""
    mapping = anchor_mapping.get("track_to_mouse", {})
    results = []
    for baseline in baseline_results:
        event = baseline.event
        midpoint_audio_s = (event.onset_s + event.offset_s) / 2
        video_s = sync.audio_to_video(midpoint_audio_s)
        frame_rows = _nearest_frame_rows(tracking_df, video_s, max_frame_gap_s)

        if frame_rows is None:
            results.append(replace(baseline, reason="no synchronized frame; ratio-only"))
            continue

        candidate_errors = {}
        # SLEAP의 nose와 torso가 유효한 프레임만 후보로 채택한다.
        required = ("nose_x", "nose_y", "torso_x", "torso_y", "track_id")
        if any(col not in frame_rows.columns for col in required):
            results.append(replace(baseline, reason="missing nose/torso points; ratio-only"))
            continue
        for _, row in frame_rows.iterrows():
            track = row["track_id"]
            mouse = mapping.get(str(track))
            if mouse is None or any(pd.isna(row[col]) for col in required):
                continue
            nose = np.array([row["nose_x"], row["nose_y"]], dtype=float)
            torso = np.array([row["torso_x"], row["torso_y"]], dtype=float)
            heading = nose - torso
            try:
                error = compare_candidate(baseline.levels_db, nose, heading, geometry)
            except (ValueError, KeyError):
                continue
            if np.isfinite(error):
                # 동일 mouse_id가 두 track에 있으면 모델이 불분명하므로 점수를 갱신하지 않는다.
                if mouse not in candidate_errors:
                    candidate_errors[mouse] = float(error)

        ranked = sorted(candidate_errors.items(), key=lambda pair: pair[1])
        if len(ranked) < 2:
            results.append(replace(
                baseline, reason="insufficient tracked candidates; ratio-only",
                candidate_errors_db=candidate_errors
            ))
            continue

        best_mouse, best_error = ranked[0]
        gap = ranked[1][1] - best_error  # 낮은 RMSE가 좋고 gap은 큰 것이 좋음.
        is_accepted = (best_error <= geometry.max_error_db
                       and gap >= geometry.min_gap_db)
        if is_accepted:
            results.append(replace(
                baseline, mouse_id=str(best_mouse), method="geometry",
                reason=f"geometry pattern RMSE={best_error:.2f} dB; gap={gap:.2f} dB",
                candidate_errors_db=candidate_errors
            ))
        else:
            # 안전장치: 기하학적 모델이 불확실하면 mouse_id는 None으로 유지.
            results.append(replace(
                baseline, mouse_id=None, method="geometry-unassigned",
                reason=f"geometry rejected: RMSE={best_error:.2f}, gap={gap:.2f} dB",
                candidate_errors_db=candidate_errors
            ))
    return results


def run_assignment(audio_dataset, events, tracking_df=None, anchor_mapping=None,
                   geometry=None, sync=None, n_fft=1024, hop_length=256,
                   min_ratio_margin_db=0.1):
    """일관된 파이프라인: baseline -> (선택적) geometry 최종 판정."""
    bias = geometry.recording_bias_db if geometry is not None else None
    # Both this legacy recording_bias_db and GUI channel gains describe
    # recording-channel calibration; applying nonzero values of both would
    # double compensate the same channel amplitude mismatch.
    if (bias and any(abs(float(v)) > 1e-8 for v in bias.values())
        and any(
            getattr(a, "apply_gain", False)
            and abs(float(getattr(a, "gain_db", 0.0))) > 1e-8
            for a in audio_dataset
        )):
        raise ValueError(
            "Conflicting amplitude calibration: disable GUI gain offsets "
            "or remove recording_bias_db from geometry.json."
        )
    baseline = ratio_only_assignment(
        audio_dataset, events, min_margin_db=min_ratio_margin_db,
        n_fft=n_fft, hop_length=hop_length, recording_bias_db=bias
    )
    if tracking_df is None or anchor_mapping is None or geometry is None:
        return baseline
    return geometry_assignment(
        baseline, tracking_df, anchor_mapping, geometry, sync or SyncConfig()
    )


# ---------------------------------------------------------
# Experiment mode: two subjects only, empirical reliability model
# ---------------------------------------------------------
from .ratio_corr import (
    EmpiricalGeoConfig, EmpiricalThreshold,
    empirical_correct_ratio, empirical_decision, pixel_to_m
)


def _find_tracked_pair(tracks, times, target_s, mapping, subjects, orientation,
                       tolerance_s=0.060):
    """Return two observed poses from ONE eligible frame nearest the event midpoint."""
    lo, hi = np.searchsorted(times, [target_s - tolerance_s - 1e-10,
                                     target_s + tolerance_s + 1e-10])
    nearby = tracks.iloc[lo:hi]
    stamp = f"video_target={target_s:.4f}s"
    if nearby.empty:
        return None, f"no tracking frame within {tolerance_s*1000:g} ms; {stamp}"
    fields = ["nose_x", "nose_y"] + (["torso_x", "torso_y"] if orientation else [])
    missing = set(fields).difference(nearby.columns)
    if missing:
        return None, f"missing tracking columns {', '.join(sorted(missing))}; {stamp}"
    frames = sorted(nearby.groupby("frame_idx", sort=False),
                    key=lambda item: (abs(float(item[1].time_video_s.iloc[0]) - target_s), item[0]))
    best_failure = (0, "mapped tracks absent")
    for frame_idx, frame in frames:
        mapped = frame.track_id.map(lambda value: mapping.get(str(value)))
        reasons, poses, sources = [], [], []
        for subject in subjects:
            rows = frame.loc[mapped == subject, fields]
            if len(rows) != 1:
                reasons.append(f"{subject}: " + ("duplicate detections" if len(rows) else "mapped track absent"))
                continue
            values = rows.iloc[0].to_numpy(dtype=float)
            if not np.isfinite(values[:2]).all():
                reasons.append(f"{subject}: missing nose")
                continue
            nose = values[:2]
            heading = nose - values[2:] if orientation else None
            if orientation and (not np.isfinite(heading).all() or np.linalg.norm(heading) <= 1e-12):
                reasons.append(f"{subject}: missing or degenerate torso direction")
                continue
            poses.append((nose, heading))
            if "pose_source" in frame:
                label = frame.loc[mapped == subject, "pose_source"].iloc[0]
                if pd.notna(label):
                    sources.append(f"{subject}={label}")
        when = float(frame.time_video_s.iloc[0])
        details = f"{stamp}; frame={frame_idx}; delta_ms={(when-target_s)*1000:+.1f}"
        if sources:
            details += "; pose_source=" + ",".join(sources)
        if not reasons and not np.array_equal(poses[0][0], poses[1][0]):
            return (poses[0][0], poses[1][0], poses[0][1], poses[1][1]), details
        if not reasons:
            reasons.append("coincident nose positions")
        rank = 1 + int(mapped.isin(subjects).sum()) + 3 * len(poses)
        if rank > best_failure[0]:
            best_failure = (rank, f"{', '.join(reasons)}; {details}")
    return None, best_failure[1]


def empirical_ratio_assignment(baseline_results, tracking_df, anchor_mapping,
                               sync: SyncConfig, geometry: GeometryConfig,
                               empirical: EmpiricalGeoConfig,
                               threshold: EmpiricalThreshold,
                               channel_subjects: dict,
                               distance_only=False):
    """Apply the Notion-defined R_amp/omega_geo empirical model.

    Requires two channels with an explicit subject mapping, stable track IDs,
    a measured pixel-to-meter transform, two correct anchors, and an
    explicitly configured decision margin. No training CSV is necessary.
    """
    if len(channel_subjects) != 2:
        raise ValueError("Empirical A/B decision requires exactly TWO channels.")
    if len(set(channel_subjects.values())) != 2:
        raise ValueError("Both channels need distinct real subject IDs.")
    (channel_a, id_a), (channel_b, id_b) = list(channel_subjects.items())
    tracks = tracking_df.sort_values("time_video_s", kind="stable").dropna(subset=["time_video_s"])
    times = tracks.time_video_s.to_numpy(dtype=float)
    results = []
    for baseline in baseline_results:
        invalid = [cid for cid in (channel_a, channel_b)
                   if not np.isfinite(baseline.levels_db.get(cid, np.nan))]
        if invalid:
            results.append(replace(baseline, method="empirical-unassigned", mouse_id=None,
                                   reason="no finite audio level: " + ", ".join(invalid)))
            continue
        target = sync.audio_to_video((baseline.event.onset_s + baseline.event.offset_s) / 2)
        pair, frame_note = _find_tracked_pair(tracks, times, target, anchor_mapping["track_to_mouse"],
                                              (id_a, id_b), not distance_only)
        if pair is None:
            results.append(replace(baseline, method="empirical-unassigned",
                                   mouse_id=None, reason=frame_note))
            continue
        nose_a, nose_b, heading_a, heading_b = pair
        try:
            # Transform both ends of the orientation vector; under a
            # homography a vector cannot be scaled directly as pixel->metre.
            H = geometry.pixel_to_meter_h
            p_a = pixel_to_m(nose_a, H)
            p_b = pixel_to_m(nose_b, H)
            # Distance-only uses only nose-nose distance. Transforming body
            # orientation through H here previously made a nose-only dataset
            # fail even though orientation does not enter ω_d.
            if distance_only:
                u_a = u_b = None
            else:
                u_a = p_a - pixel_to_m(nose_a - heading_a, H)
                u_b = p_b - pixel_to_m(nose_b - heading_b, H)
            r_corr, weights = empirical_correct_ratio(
                baseline.levels_db[channel_a], baseline.levels_db[channel_b],
                p_a, p_b, u_a, u_b, empirical, distance_only
            )
            mouse = empirical_decision(r_corr, threshold, id_a, id_b)
        except (ValueError, ZeroDivisionError, FloatingPointError) as exc:
            results.append(replace(baseline, method="empirical-unassigned",
                                   mouse_id=None, reason=f"invalid geometry: {exc}; {frame_note}"))
            continue
        method = "distance-weight" if distance_only else "geometry-weight"
        weighting = (
            f"distance={weights['distance_m']:.4f}m; "
            f"omega_d={weights['omega_d']:.3f}"
            if distance_only else
            f"omega_d={weights['omega_d']:.3f}; "
            f"omega_theta={weights['omega_theta']:.3f}; "
            f"omega_geo={weights['omega_geo']:.3f}"
        )
        results.append(replace(
            baseline, method=method, mouse_id=mouse,
            reason=(f"{frame_note}; scale_source={(geometry.calibration_info or {}).get('method', 'provided_transform')}; "
                    f"R_corr={r_corr:+.4f} log-unit; "
                    f"{weighting}; omega_safe={weights['omega_safe']:.3f}; "
                    f"center={threshold.r_mid:+.3f} log; "
                    f"half_width={threshold.half_width:.4f} log; "
                    f"threshold_source={'manual' if threshold.manual_margin is not None else 'legacy-fit'}; "
                    f"{'assigned' if mouse else 'unassigned: within corrected threshold'}"),
            candidate_errors_db={**baseline.candidate_errors_db,
                                 "R_corr_log": r_corr,
                                 "omega_d": weights["omega_d"],
                                 "omega_theta": weights["omega_theta"],
                                 "omega_geo": weights["omega_geo"]}
        ))
    return results


def run_empirical_assignment(audio_dataset, events, tracking_df, anchor_mapping,
                             geometry, empirical, threshold, channel_subjects,
                             sync=None, distance_only=False,
                             n_fft=1024, hop_length=256,
                             min_ratio_margin_db=0.1):
    """GUI test tab calls this after checking all required measured inputs."""
    channels = {a.channel_id for a in audio_dataset}
    if channels != set(channel_subjects) or len(channels) != 2:
        raise ValueError("Exactly two mapped audio channels are required.")
    if geometry is None or empirical is None or threshold is None:
        raise ValueError("Measured geometry, empirical parameters, and a manual log-ratio threshold required.")
    if tracking_df is None or anchor_mapping is None or sync is None:
        raise ValueError("Tracking, anchor IDs and synchronized start points required.")
    # Explicit association is a scientific input, not inferred from track order.
    # Reject old or stale mappings even when this function is called without GUI.
    from video.track_anchor import validate_audio_video_mapping
    validate_audio_video_mapping(anchor_mapping, channel_subjects)
    bias = geometry.recording_bias_db
    if (bias and any(abs(float(v)) > 1e-8 for v in bias.values())
        and any(
            getattr(a, "apply_gain", False)
            and abs(float(getattr(a, "gain_db", 0.0))) > 1e-8
            for a in audio_dataset
        )):
        raise ValueError(
            "Conflicting amplitude calibration: disable GUI gain offsets "
            "or remove recording_bias_db from geometry.json."
        )
    baseline = ratio_only_assignment(
        audio_dataset, events, n_fft=n_fft, hop_length=hop_length,
        recording_bias_db=bias, min_margin_db=min_ratio_margin_db
    )
    return empirical_ratio_assignment(
        baseline, tracking_df, anchor_mapping, sync, geometry,
        empirical, threshold, channel_subjects,
        distance_only=distance_only
    )

