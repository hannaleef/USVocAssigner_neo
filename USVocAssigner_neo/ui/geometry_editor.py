"""Direct geometry settings, independent of an external calibration file."""
from dataclasses import asdict
import json
import numpy as np
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QFormLayout,
    QDoubleSpinBox, QGridLayout, QComboBox, QDialogButtonBox, QPushButton,
    QFileDialog, QMessageBox)
from PySide6.QtCore import QObject, QRunnable, Signal, Slot, QThreadPool
from video.spatial_scale import BODY_LENGTH_M, BODY_WIDTH_M, BODY_SOURCE, estimate_video_geometry
from voc_assign.ratio_corr import GeometryConfig, EmpiricalGeoConfig


def settings_to_dict(geometry, empirical):
    if geometry is None:
        return None
    data = asdict(geometry)
    data['pixel_to_meter_h'] = geometry.pixel_to_meter_h.tolist()
    data['empirical'] = asdict(empirical) if empirical is not None else None
    return data


def settings_from_dict(data):
    values = dict(data)
    empirical = values.pop('empirical', None)
    values.pop('threshold', None)  # Keep the visible manual threshold.
    values['pixel_to_meter_h'] = np.asarray(values['pixel_to_meter_h'], float)
    h = values['pixel_to_meter_h']
    if h.shape != (3, 3) or not np.isfinite(h).all() or np.linalg.matrix_rank(h) != 3:
        raise ValueError('좌표 변환 행렬은 유한한 값의 가역 3×3 행렬이어야 합니다.')
    return GeometryConfig(**values), (EmpiricalGeoConfig(**empirical)
                                     if empirical is not None else None)


class EstimateSignals(QObject):
    finished = Signal(object, str)


class EstimateJob(QRunnable):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.signals = EstimateSignals()

    def run(self):
        try:
            result = estimate_video_geometry(*self.args)
            self.signals.finished.emit(result, "")
        except Exception as error:
            self.signals.finished.emit(None, str(error))


class GeometryEditor(QDialog):
    def __init__(self, geometry=None, empirical=None, parent=None, tracking=None, video_path=None, track_ids=None):
        super().__init__(parent)
        self.setWindowTitle('Geometry — 직접 입력')
        self.setMinimumWidth(600)
        self.geometry = geometry or GeometryConfig({}, np.eye(3))
        self.result_settings = None
        self.tracking = tracking
        self.video_path = video_path
        self.track_ids = track_ids
        self.estimate_info = self.geometry.calibration_info
        layout = QVBoxLayout(self)
        info = QLabel('거리·각도 가중치는 추적 좌표로 자동 계산합니다. 길이 단위: m.\n'
                      'C57BL/6 성별·주령 미상: 몸길이 0.086 m (10주령 연구의 참고 평균).\n'
                      '몸폭 0.030 m는 문헌 평균이 아닌 임시값입니다. 영상 추정 또는 실측으로 바꾸세요.\n'
                      '계수 기본값은 1, 가중치 하한은 0.3입니다.')
        info.setWordWrap(True)
        layout.addWidget(info)
        form = QFormLayout()
        self.fields = {}
        labels = {'body_length_m': '몸길이 L (m)', 'body_width_m': '몸폭 W (m)',
                  'beta': '거리 계수 β', 'alpha_theta': '각도 계수 α',
                  'omega_min': '가중치 하한 ω_min (0 < 값 ≤ 1)',
                  'k': 'k (기존 설정 호환; 수동 임계값에는 미사용)'}
        for key, label in labels.items():
            spin = QDoubleSpinBox()
            spin.setDecimals(8)
            spin.setRange(0 if key == 'alpha_theta' else 0.00000001,
                          1 if key == 'omega_min' else 1000000)
            spin.setValue(getattr(empirical, key, {'body_length_m': BODY_LENGTH_M, 'body_width_m': BODY_WIDTH_M, 'omega_min': 0.3}.get(key, 1.0)))
            self.fields[key] = spin
            form.addRow(label, spin)
        self.mode = QComboBox()
        self.mode.addItems(['product', 'complement'])
        self.mode.setCurrentText(getattr(empirical, 'geometry_weight_mode', 'product'))
        form.addRow('거리·각도 결합 방식', self.mode)
        layout.addLayout(form)
        preset = QPushButton('C57BL/6 참고 크기 적용 (몸길이 8.6 cm / 몸폭 임시 3 cm)')
        self.preset_button = preset
        preset.clicked.connect(lambda: (
            self.fields['body_length_m'].setValue(BODY_LENGTH_M),
            self.fields['body_width_m'].setValue(BODY_WIDTH_M)))
        layout.addWidget(preset)
        source = QLabel(f'<a href="{BODY_SOURCE}">몸길이 출처: Chakraborty et al., 2017, Table 1</a>')
        source.setOpenExternalLinks(True)
        layout.addWidget(source)
        self.estimate_button = QPushButton('영상에서 축척·몸폭 자동 추정 (위에서 촬영한 영상)')
        self.estimate_button.setEnabled(tracking is not None and bool(video_path))
        self.estimate_button.clicked.connect(self.start_estimation)
        layout.addWidget(self.estimate_button)
        self.estimate_status = QLabel('평균 몸길이를 기준으로 한 근사 축척입니다. 원근 보정/실측값은 아닙니다.')
        self.estimate_status.setWordWrap(True)
        layout.addWidget(self.estimate_status)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        self.fields['omega_min'].valueChanged.connect(self.update_warning)
        self.update_warning()
        layout.addWidget(QLabel('영상 pixel → 실제 좌표 m 변환 행렬 (행 순서)'))
        grid = QGridLayout()
        self.matrix = []
        for r in range(3):
            row = []
            for c in range(3):
                spin = QDoubleSpinBox()
                spin.setDecimals(10)
                spin.setRange(-1e9, 1e9)
                spin.setValue(float(self.geometry.pixel_to_meter_h[r, c]))
                grid.addWidget(spin, r, c)
                row.append(spin)
            self.matrix.append(row)
        layout.addLayout(grid)
        layout.addWidget(QLabel('단순 축척: h00·h11에 m/pixel 입력, h22=1, 나머지=0.\n'
                                '모든 행렬 원소를 1로 설정하면 좌표 변환이 불가능합니다.'))
        load = QPushButton('기존 geometry.json 가져오기 (선택)')
        self.import_button = load
        load.clicked.connect(self.import_json)
        layout.addWidget(load)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.buttons = buttons
        buttons.accepted.connect(self.apply_values)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def start_estimation(self):
        self.estimate_button.setEnabled(False)
        self.import_button.setEnabled(False)
        self.preset_button.setEnabled(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        for spin in self.fields.values():
            spin.setEnabled(False)
        for row in self.matrix:
            for spin in row:
                spin.setEnabled(False)
        self.estimate_status.setText('영상 표본을 분석하고 있습니다…')
        self.job = EstimateJob((self.video_path, self.tracking.copy(),
                                self.fields['body_length_m'].value(), self.track_ids))
        self.job.signals.finished.connect(self.finish_estimation)
        QThreadPool.globalInstance().start(self.job)

    @Slot(object, str)
    def finish_estimation(self, result, error):
        self.estimate_button.setEnabled(True)
        self.import_button.setEnabled(True)
        self.preset_button.setEnabled(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        for spin in self.fields.values():
            spin.setEnabled(True)
        for row in self.matrix:
            for spin in row:
                spin.setEnabled(True)
        if error:
            self.estimate_status.setText('추정하지 못했습니다: ' + error + ' 직접 입력은 가능합니다.')
            return
        matrix, width, self.estimate_info = result
        self.estimate_info['video_path'] = str(self.video_path)
        self.estimate_info['track_ids'] = self.track_ids
        for r in range(3):
            for c in range(3):
                self.matrix[r][c].setValue(float(matrix[r,c]))
        if width is not None:
            self.fields['body_width_m'].setValue(width)
        self.estimate_status.setText(
            f"근사 축척 {matrix[0,0]*1000:.4f} mm/pixel; 표본 {self.estimate_info['samples']}개. " +
            (f"몸폭 추정 {width*1000:.1f} mm." if width is not None else
             '몸폭 윤곽 추정 실패: 현재 몸폭은 유지됩니다. 직접 확인하세요.'))

    def update_warning(self):
        self.warning.setText('ω_min=1: 거리·각도 보정 효과가 사라집니다.'
                             if self.fields['omega_min'].value() == 1 else
                             '설정한 몸 크기·축척·계수로 거리·각도 가중치를 자동 계산합니다.')

    def import_json(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Geometry', '', 'JSON (*.json)')
        if not path:
            return
        try:
            with open(path, encoding='utf-8') as handle:
                geometry, empirical = settings_from_dict(json.load(handle))
            self.geometry = geometry
            self.estimate_info = geometry.calibration_info
            for r in range(3):
                for c in range(3):
                    self.matrix[r][c].setValue(float(geometry.pixel_to_meter_h[r, c]))
            for key, spin in self.fields.items():
                spin.setValue(getattr(empirical, key, {'body_length_m': BODY_LENGTH_M, 'body_width_m': BODY_WIDTH_M, 'omega_min': 0.3}.get(key, 1.0)))
            self.mode.setCurrentText(getattr(empirical, 'geometry_weight_mode', 'product'))
        except (OSError, ValueError, TypeError, KeyError) as error:
            QMessageBox.warning(self, 'Geometry', str(error))

    def apply_values(self):
        try:
            data = settings_to_dict(self.geometry, None)
            data['pixel_to_meter_h'] = [[spin.value() for spin in row]
                                        for row in self.matrix]
            data['calibration_info'] = dict(self.estimate_info) if self.estimate_info else {
                'method': 'manual', 'absolute_calibration': False,
                'body_length_source': BODY_SOURCE if self.fields['body_length_m'].value() == BODY_LENGTH_M else 'user_input',
                'body_width_source': 'provisional_not_literature_mean' if self.fields['body_width_m'].value() == BODY_WIDTH_M else 'user_input'}
            if self.estimate_info and self.estimate_info.get('meters_per_pixel'):
                expected = np.diag([self.estimate_info['meters_per_pixel']]*2+[1.0])
                if (not np.allclose(data['pixel_to_meter_h'], expected, rtol=1e-7, atol=1e-10) or
                    not np.isclose(self.fields['body_length_m'].value(), self.estimate_info['body_length_m'])):
                    data['calibration_info'] = {'method': 'manual', 'absolute_calibration': False}
            if data['calibration_info'].get('estimated_width_m') is not None:
                data['calibration_info']['width_overridden'] = not np.isclose(
                    self.fields['body_width_m'].value(), data['calibration_info']['estimated_width_m'])
            data['empirical'] = {key: spin.value() for key, spin in self.fields.items()}
            data['empirical']['geometry_weight_mode'] = self.mode.currentText()
            self.result_settings = settings_from_dict(data)
        except (ValueError, TypeError, KeyError) as error:
            QMessageBox.warning(self, 'Geometry', str(error))
            return
        self.accept()
