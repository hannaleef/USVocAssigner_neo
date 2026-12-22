"""Optional PySide6 USVSEG-derived detector controls."""
from dataclasses import replace
from pathlib import Path
import threading

from PySide6.QtCore import Qt, QRectF
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGraphicsRectItem, QGroupBox, QLabel, QMessageBox,
    QProgressDialog, QPushButton, QSpinBox, QVBoxLayout,
)
import pyqtgraph as pg

from audio.usv_detect import DetectionConfig, LABEL_SPEC, detect_and_save


def add_label_box(plot, event):
    """Plot a physical-coordinate rectangle for labels with frequency bounds."""
    if event.fmin_hz is None or event.fmax_hz is None:
        return None
    rect = QGraphicsRectItem(QRectF(
        event.onset_s, event.fmin_hz,
        event.offset_s-event.onset_s, event.fmax_hz-event.fmin_hz,
    ))
    rect.setPen(pg.mkPen("#B8EE88", width=1.6))
    rect.setZValue(40)
    rect.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
    rect.setAcceptHoverEvents(False)
    plot.addItem(rect, ignoreBounds=True)
    return rect


class DetectionPanel(QGroupBox):
    def __init__(self, main, job_class):
        super().__init__("Automatic USV detection (experimental)", main.ui.tab_default_analyze)
        self.main = main
        self.job_class = job_class
        self.config = DetectionConfig()
        self.job = None
        self.cancel_event = None
        self.progress_dialog = None
        layout = QVBoxLayout(self)
        summary = QLabel("USVSEG-derived · 300 kHz · FFT/window 2048 · hop 128")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.button = QPushButton("Detect USVs and create labels…")
        self.button.clicked.connect(self.start)
        layout.addWidget(self.button)

    def cancel(self):
        if self.cancel_event is not None:
            self.cancel_event.set()

    def start(self):
        if self.job is not None:
            return
        m = self.main
        available = [(i, a) for i, a in enumerate(m.audio_slots) if a is not None]
        if not available:
            QMessageBox.information(m, "USV detection", "Load audio first.")
            return
        dialog = QDialog(m)
        dialog.setWindowTitle("USV detection settings")
        form = QFormLayout(dialog)
        ch = QComboBox(dialog)
        for i, a in available:
            ch.addItem(f"Ch {i+1} · {a.sr/1000:g} kHz · {a.duration_s:.1f} s", i)
        form.addRow("Audio channel", ch)
        form.addRow(QLabel("Fixed analysis grid: 300 kHz, FFT/window 2048, hop 128"))
        cfg = self.config
        fields = {}
        def decimal(key, title, low, high, step, value, suffix):
            spin = QDoubleSpinBox(dialog)
            spin.setDecimals(2)
            spin.setRange(low, high)
            spin.setSingleStep(step)
            spin.setValue(value)
            spin.setSuffix(suffix)
            fields[key] = spin
            form.addRow(title, spin)
        decimal("fmin_hz", "Minimum frequency", 0, 149.9, 1, cfg.fmin_hz/1000, " kHz")
        decimal("fmax_hz", "Maximum frequency", .1, 150, 1, cfg.fmax_hz/1000, " kHz")
        decimal("min_duration_ms", "Minimum duration", .5, 3400, 1, cfg.min_duration_ms, " ms")
        decimal("max_duration_ms", "Maximum duration", .5, 10000, 100, cfg.max_duration_ms, " ms")
        decimal("threshold_sigma", "Noise threshold multiplier", .1, 30, .5, cfg.threshold_sigma, " × σ")
        decimal("min_threshold_db", "Minimum flattened threshold", 0, 40, .5, cfg.min_threshold_db, " dB")
        chunk = QSpinBox(dialog)
        chunk.setRange(256, 16384)
        chunk.setSingleStep(256)
        chunk.setValue(cfg.block_frames)
        form.addRow("Chunk frames", chunk)
        note = QLabel("Candidate boxes, not verified calls. Overlapping components remain separate. "
                      "Source Nyquist limits the usable frequency band. "
                      "Long files can take substantial CPU time.")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = {key: spin.value() for key, spin in fields.items()}
        values["fmin_hz"] *= 1000
        values["fmax_hz"] *= 1000
        values["block_frames"] = chunk.value()
        cfg = replace(cfg, **values)
        try:
            cfg.validate()
            index = ch.currentData()
            audio = m.audio_slots[index]
            if audio.duration_s > 3600:
                raise ValueError("Maximum detection duration is 60 minutes.")
            if min(cfg.fmax_hz, audio.sr/2) <= cfg.fmin_hz:
                raise ValueError("Search band is above the source Nyquist limit.")
        except (ValueError, IndexError) as exc:
            QMessageBox.warning(m, "USV detection", str(exc))
            return
        default = audio.path.with_name(audio.path.stem+".usvseg.csv") if audio.path else Path("usvseg.csv")
        path, _ = QFileDialog.getSaveFileName(m, "Save candidate label CSV", str(default), "CSV (*.csv)")
        if not path:
            return
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        protected = [Path(a.path).resolve() for a in m.audio_slots if a is not None and a.path]
        protected += [Path(p).resolve() for p in m.label_paths if p]
        if dest.resolve() in protected:
            QMessageBox.warning(m, "USV detection", "Choose a new CSV path; loaded input files will not be overwritten.")
            return
        if dest.exists() and str(dest) != path:
            if QMessageBox.question(m, "Overwrite CSV?", str(dest)) != QMessageBox.StandardButton.Yes:
                return
        self.config = cfg
        self.pending = (index, audio, str(dest), m.label_paths[index])
        self.cancel_event = threading.Event()
        self.job = self.job_class(detect_and_save, (audio, cfg, str(dest)), self.cancel_event)
        self.progress_dialog = QProgressDialog("Detecting USV candidates…", "Cancel", 0, 100, m)
        self.progress_dialog.setWindowTitle("USV detection")
        self.progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress_dialog.setMinimumDuration(0)
        self.progress_dialog.setAutoClose(False)
        self.progress_dialog.setAutoReset(False)
        self.progress_dialog.canceled.connect(self.cancel)
        self.job.signals.progress.connect(self.progress_dialog.setValue)
        self.job.signals.finished.connect(self.finished)
        self.button.setEnabled(False)
        self.progress_dialog.setValue(0)
        m.pool.start(self.job)

    def finished(self, events, error):
        m = self.main
        index, audio, path, old_path = self.pending
        self.job = None
        self.cancel_event = None
        if self.progress_dialog is not None:
            self.progress_dialog.close()
            self.progress_dialog.deleteLater()
            self.progress_dialog = None
        self.button.setEnabled(True)
        if error:
            if "canceled" in error.lower():
                m.statusBar().showMessage("USV detection canceled.", 5000)
            else:
                QMessageBox.critical(m, "USV detection", error)
            return
        if (index >= len(m.audio_slots) or m.audio_slots[index] is not audio
                or m.label_paths[index] != old_path):
            QMessageBox.information(m, "USV detection", f"CSV saved: {path}\nInputs changed; import it manually.")
            return
        if old_path and QMessageBox.question(
            m, "Use candidate labels?",
            f"Saved {len(events)} candidates. Replace Ch {index+1}'s active label selection?\n"
            "The old label file remains unchanged.",
        ) != QMessageBox.StandardButton.Yes:
            return
        m.label_paths[index] = path
        m.label_specs[index] = dict(LABEL_SPEC)
        m.label_events[index] = events
        m.label_rows[index]["path"].setText(path)
        m.label_rows[index]["path"].setToolTip(path)
        m._recompute_label_events()
        QMessageBox.information(m, "USV detection", f"Saved and loaded {len(events)} candidate boxes.\n{path}")
