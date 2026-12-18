"""Approximate top-view scale from a body-length prior, never absolute calibration."""
import cv2
import numpy as np

BODY_LENGTH_M = 0.086
BODY_WIDTH_M = 0.030  # Engineering placeholder, NOT a published C57BL/6 mean.
BODY_SOURCE = 'https://pmc.ncbi.nlm.nih.gov/articles/PMC5459603/'


def estimate_pose_scale(tracking, body_length_m, track_ids=None):
    required = ['frame_idx', 'nose_x', 'nose_y', 'tail_base_x', 'tail_base_y']
    if tracking is None or any(c not in tracking for c in required):
        raise ValueError('축척 추정에는 코와 꼬리 시작점의 추적 좌표가 필요합니다.')
    if not np.isfinite(body_length_m) or body_length_m <= 0:
        raise ValueError('몸길이는 양수여야 합니다.')
    df = tracking.copy()
    if track_ids is not None:
        if not track_ids:
            raise ValueError('축척 추정에 사용할 영상 개체를 선택하세요.')
        df = df[df.track_id.astype(str).isin(track_ids)]
    df = df.dropna(subset=required)
    for name in ('nose_score', 'tail_base_score', 'torso_score'):
        if name in df:
            df = df[df[name] >= 0.5]
    p = df[['nose_x', 'nose_y']].to_numpy(float)
    q = df[['tail_base_x', 'tail_base_y']].to_numpy(float)
    lengths = np.linalg.norm(p-q, axis=1)
    good = np.isfinite(lengths) & (lengths >= 10)
    if {'torso_x', 'torso_y'}.issubset(df):
        torso = df[['torso_x', 'torso_y']].to_numpy(float)
        path = np.linalg.norm(p-torso, axis=1) + np.linalg.norm(torso-q, axis=1)
        good &= np.isfinite(path) & (lengths / np.maximum(path, 1e-12) >= 0.90)
    df = df.loc[good].copy()
    lengths = lengths[good]
    if len(df) < 10 or df.frame_idx.nunique() < 5:
        raise ValueError('잘 펴진 몸의 유효 추적 표본이 부족합니다 (10개, 5프레임 이상 필요).')
    lo, hi = np.quantile(lengths, [0.1, 0.9])
    df = df.loc[(lengths >= lo) & (lengths <= hi)].copy()
    lengths = lengths[(lengths >= lo) & (lengths <= hi)]
    if len(lengths) < 5:
        raise ValueError('몸길이 이상치를 제외한 추적 표본이 부족합니다.')
    # More extended poses, but avoid extreme detections.
    pixels = float(np.quantile(lengths, 0.75))
    scale = float(body_length_m / pixels)
    spread = float(np.std(lengths) / np.mean(lengths))
    if spread > 0.30:
        raise ValueError('영상 크기 변화가 너무 큽니다. 원근/추적을 확인하고 실측 축척을 입력하세요.')
    info = dict(method='body_prior_top_view', body_length_m=float(body_length_m),
                body_length_source=(BODY_SOURCE if np.isclose(body_length_m, BODY_LENGTH_M) else 'user_input'), length_px=pixels,
                meters_per_pixel=scale, samples=len(lengths), relative_spread=spread,
                absolute_calibration=False,
                assumption='Top view, flat arena, uniform scale; body-length prior, not measured geometry')
    return np.diag([scale, scale, 1.0]), info, df


def silhouette_width(frame, row, other_centers=()):
    """Dark connected component around torso; reject borders and merged animals."""
    nose = np.array([row.nose_x, row.nose_y], float)
    tail = np.array([row.tail_base_x, row.tail_base_y], float)
    length = np.linalg.norm(nose-tail)
    if not np.isfinite(length) or length < 10:
        return None
    center = (nose+tail)/2
    radius = int(np.ceil(length*0.7))
    x0, y0 = np.floor(center-radius).astype(int)
    x1, y1 = np.ceil(center+radius).astype(int)
    if x0 < 0 or y0 < 0 or x1 >= frame.shape[1] or y1 >= frame.shape[0]:
        return None
    gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    if np.std(gray) < 5:
        return None
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    seed = np.array([getattr(row, 'torso_x', center[0]),
                     getattr(row, 'torso_y', center[1])], float)
    if not np.isfinite(seed).all():
        return None
    sx, sy = np.rint(seed-[x0,y0]).astype(int)
    if not (0 <= sx < labels.shape[1] and 0 <= sy < labels.shape[0]):
        return None
    component = labels[sy,sx]
    if component == 0:
        return None
    bx, by, bw, bh, area = stats[component]
    if bx <= 0 or by <= 0 or bx+bw >= labels.shape[1] or by+bh >= labels.shape[0]:
        return None
    for point in other_centers:
        if not np.isfinite(point).all():
            continue
        ox, oy = np.rint(np.asarray(point)-[x0,y0]).astype(int)
        if 0 <= ox < labels.shape[1] and 0 <= oy < labels.shape[0] and labels[oy,ox] == component:
            return None
    ys, xs = np.where(labels == component)
    points = np.column_stack((xs+x0, ys+y0))-tail
    along = (nose-tail)/length
    axial = points @ along / length
    across = points @ np.array([-along[1],along[0]])
    widths = []
    for low in (0.3, 0.4, 0.5, 0.6):
        values = across[(axial >= low) & (axial < low+0.1)]
        if len(values) >= 10:
            widths.append(float(np.quantile(values,.98)-np.quantile(values,.02)))
    if not widths:
        return None
    width = float(np.median(widths))
    return width if 0.12 <= width/length <= 0.65 else None


def estimate_video_geometry(video_path, tracking, body_length_m, track_ids=None):
    matrix, info, valid = estimate_pose_scale(tracking, body_length_m, track_ids)
    frames = sorted(valid.frame_idx.unique())
    sample_frames = [frames[i] for i in np.unique(np.linspace(0,len(frames)-1,min(60,len(frames))).astype(int))]
    widths = []
    capture = cv2.VideoCapture(str(video_path))
    try:
        if capture.isOpened():
            for frame_id in sample_frames:
                capture.set(cv2.CAP_PROP_POS_FRAMES, int(frame_id))
                ok, frame = capture.read()
                if not ok:
                    continue
                for row in valid[valid.frame_idx == frame_id].itertuples():
                    others = tracking[(tracking.frame_idx == frame_id) &
                                      (tracking.track_id.astype(str) != str(row.track_id))]
                    centers = others[['center_x','center_y']].to_numpy(float) if {'center_x','center_y'}.issubset(others) else []
                    width = silhouette_width(frame, row, centers)
                    if width is not None:
                        widths.append(width)
    finally:
        capture.release()
    width_m = float(np.median(widths)*matrix[0,0]) if len(widths) >= 5 else None
    info.update(width_samples=len(widths), estimated_width_m=width_m,
                width_method='dark_silhouette' if width_m is not None else 'not_available')
    return matrix, width_m, info
