"""Inspect an event frame and record approximate nose and torso landmarks."""
import cv2
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QGraphicsScene,
                               QGraphicsView, QLabel, QPushButton, QVBoxLayout)


class FrameView(QGraphicsView):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dialog.add_point(self.mapToScene(event.position().toPoint()))
        else:
            super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.scene():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class PoseReview(QDialog):
    def __init__(self, video_path, fps, sync, events, subjects, parent):
        super().__init__(parent)
        self.setWindowTitle("발성 프레임 좌표 검토")
        self.resize(920, 720)
        self.capture = cv2.VideoCapture(video_path)
        if not self.capture.isOpened():
            raise ValueError("영상을 열 수 없어.")
        self.subjects = subjects
        self.points = []
        self.markers = []
        self.records = []
        layout = QVBoxLayout(self)
        self.events = QComboBox()
        for event in events:
            target = sync.audio_to_video((event.onset_s + event.offset_s) / 2)
            frame = int(round(target * fps))
            if 0 <= frame < int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT)):
                self.events.addItem(f"오디오 {event.onset_s:.5f}–{event.offset_s:.5f} s / 영상 {frame/fps:.3f} s / #{frame}", frame)
        layout.addWidget(self.events)
        self.hint = QLabel()
        layout.addWidget(self.hint)
        self.scene = QGraphicsScene(self)
        self.view = FrameView(self.scene)
        self.view.dialog = self
        layout.addWidget(self.view, 1)
        self.undo = QPushButton("최근 점 취소")
        self.undo.clicked.connect(self.undo_point)
        layout.addWidget(self.undo)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept_landmarks)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.events.currentIndexChanged.connect(self.show_frame)
        self.show_frame()

    def show_frame(self):
        self.scene.clear()
        self.points.clear()
        self.markers.clear()
        self.loaded = False
        frame = self.events.currentData()
        if frame is not None:
            self.capture.set(cv2.CAP_PROP_POS_FRAMES, frame)
            ok, image = self.capture.read()
            if ok:
                height, width = image.shape[:2]
                qimage = QImage(image.data, width, height, image.strides[0], QImage.Format.Format_BGR888)
                self.scene.addPixmap(QPixmap.fromImage(qimage))
                self.scene.setSceneRect(0, 0, width, height)
                self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
                self.loaded = True
        self.update_hint()

    def update_hint(self):
        n = len(self.points)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(n == 4)
        self.undo.setEnabled(n > 0)
        if not self.loaded:
            self.hint.setText("표시할 수 있는 영상 프레임이 없어. 동기화 시각을 확인해.")
        elif n == 4:
            self.hint.setText("두 개체의 표시를 확인하고 OK를 누르면 이 프레임에 적용돼.")
        else:
            point = "코끝" if n % 2 == 0 else "몸통 중앙"
            self.hint.setText(f"{self.subjects[n // 2]}의 {point}을 클릭해. 식별이 어려우면 취소해.")

    def add_point(self, point):
        if not self.loaded or len(self.points) >= 4 or not self.scene.sceneRect().contains(point):
            return
        color = QColor("#37eea2" if len(self.points) < 2 else "#ffae48")
        x, y = point.x(), point.y()
        dot = self.scene.addEllipse(x-3, y-3, 6, 6, QPen(color), QBrush(color))
        caption = self.scene.addSimpleText(self.subjects[len(self.points)//2] + (" nose" if len(self.points)%2 == 0 else " torso"))
        caption.setBrush(QBrush(color))
        caption.setPos(point + QPointF(5, -10))
        self.markers.append((dot, caption))
        self.points.append((x, y))
        self.update_hint()

    def undo_point(self):
        if self.points:
            self.points.pop()
            for item in self.markers.pop():
                self.scene.removeItem(item)
            self.update_hint()

    def accept_landmarks(self):
        if len(self.points) == 4:
            for i, subject in enumerate(self.subjects):
                nose, torso = self.points[2*i:2*i+2]
                self.records.append(dict(frame_idx=self.events.currentData(), subject_id=subject,
                                         nose_x=nose[0], nose_y=nose[1], torso_x=torso[0], torso_y=torso[1]))
            self.accept()

    def done(self, result):
        self.capture.release()
        super().done(result)
