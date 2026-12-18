"""Direct geometry settings, independent of an external calibration file."""
from dataclasses import asdict
import json
import numpy as np
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QFormLayout,
    QDoubleSpinBox, QGridLayout, QComboBox, QDialogButtonBox, QPushButton,
    QFileDialog, QMessageBox)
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


class GeometryEditor(QDialog):
    def __init__(self, geometry=None, empirical=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Geometry — 직접 입력')
        self.setMinimumWidth(600)
        self.geometry = geometry or GeometryConfig({}, np.eye(3))
        self.result_settings = None
        layout = QVBoxLayout(self)
        info = QLabel('거리·각도 가중치는 추적 좌표로 자동 계산합니다.\n'
                      '여기서는 계산에 필요한 크기·축척·계수만 입력합니다. 길이 단위는 m입니다.\n'
                      '크기·계수 기본값은 1이며, 가중치 하한은 기존값 0.3을 유지합니다.\n'
                      '기본값은 실측값이 아닙니다. 몸길이·몸폭 1 = 1 m입니다.\n'
                      '단위행렬은 1 pixel = 1 m를 뜻하므로 실제 영상 축척으로 수정하세요.')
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
            spin.setValue(getattr(empirical, key, 0.3 if key == 'omega_min' else 1.0))
            self.fields[key] = spin
            form.addRow(label, spin)
        self.mode = QComboBox()
        self.mode.addItems(['product', 'complement'])
        self.mode.setCurrentText(getattr(empirical, 'geometry_weight_mode', 'product'))
        form.addRow('거리·각도 결합 방식', self.mode)
        layout.addLayout(form)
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
        load.clicked.connect(self.import_json)
        layout.addWidget(load)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.apply_values)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_warning(self):
        self.warning.setText('ω_min=1: 거리·각도 보정 효과가 사라집니다.'
                             if self.fields['omega_min'].value() == 1 else
                             '입력한 실측값과 계수로 거리·각도 보정을 계산합니다.')

    def import_json(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Geometry', '', 'JSON (*.json)')
        if not path:
            return
        try:
            with open(path, encoding='utf-8') as handle:
                geometry, empirical = settings_from_dict(json.load(handle))
            self.geometry = geometry
            for r in range(3):
                for c in range(3):
                    self.matrix[r][c].setValue(float(geometry.pixel_to_meter_h[r, c]))
            for key, spin in self.fields.items():
                spin.setValue(getattr(empirical, key, 0.3 if key == 'omega_min' else 1.0))
            self.mode.setCurrentText(getattr(empirical, 'geometry_weight_mode', 'product'))
        except (OSError, ValueError, TypeError, KeyError) as error:
            QMessageBox.warning(self, 'Geometry', str(error))

    def apply_values(self):
        try:
            data = settings_to_dict(self.geometry, None)
            data['pixel_to_meter_h'] = [[spin.value() for spin in row]
                                        for row in self.matrix]
            data['empirical'] = {key: spin.value() for key, spin in self.fields.items()}
            data['empirical']['geometry_weight_mode'] = self.mode.currentText()
            self.result_settings = settings_from_dict(data)
        except (ValueError, TypeError, KeyError) as error:
            QMessageBox.warning(self, 'Geometry', str(error))
            return
        self.accept()
