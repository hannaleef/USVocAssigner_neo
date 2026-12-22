import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
import numpy as np

from audio.data_load import AudioData, load_labels
from audio.usv_detect import (
    DetectionConfig, LABEL_SPEC, detect_usv, save_detection_csv,
    _read_grid, _connect_tiles,
)
from scipy.signal import resample_poly


class TestUSVDetection(unittest.TestCase):
    def audio(self, sr, signal=True):
        rng = np.random.default_rng(32)
        t = np.arange(int(sr*.6))/sr
        x = rng.normal(0,.001,len(t)).astype(np.float32) if signal else np.zeros(len(t),np.float32)
        if signal:
            for freq in (45000,90000):
                x += (.15*np.sin(2*np.pi*freq*t)*((t>=.14)&(t<.22))).astype(np.float32)
        return AudioData('test',None,sr,x)

    def test_two_components_crossing_chunk_boundary_and_csv(self):
        for fs in (300000,250000):
            with self.subTest(fs=fs):
                audio = self.audio(fs)
                cfg = replace(DetectionConfig(),block_frames=256)
                events = detect_usv(audio,cfg)
                self.assertEqual(len(events),2)
                for event,f in zip(sorted(events,key=lambda e:e.fmin_hz),(45000,90000)):
                    self.assertLess(abs(event.onset_s-.14),.015)
                    self.assertLess(abs(event.offset_s-.22),.015)
                    self.assertLess(event.fmin_hz,f)
                    self.assertGreater(event.fmax_hz,f)
                    self.assertLessEqual(event.fmax_hz,fs/2)
                with tempfile.TemporaryDirectory() as temp:
                    path=Path(temp)/'box.csv'
                    save_detection_csv(path,events)
                    loaded=load_labels(path,table_spec=LABEL_SPEC)
                    np.testing.assert_allclose(
                        [(e.onset_s,e.offset_s,e.fmin_hz,e.fmax_hz) for e in loaded],
                        [(e.onset_s,e.offset_s,e.fmin_hz,e.fmax_hz) for e in events])

    def test_silence_empty_csv(self):
        events=detect_usv(self.audio(300000,False))
        self.assertEqual(events,[])
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'empty.csv'
            save_detection_csv(p,events)
            self.assertEqual(load_labels(p,table_spec=LABEL_SPEC),[])

    def test_resampling_alignment(self):
        audio=self.audio(250000)
        expected=resample_poly(audio.samples,6,5)
        np.testing.assert_allclose(_read_grid(audio,12345,34567,300000),
                                   expected[12345:34567],atol=1e-6)

    def test_cancel(self):
        cancel=threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            detect_usv(self.audio(300000),cancel_event=cancel)

    def test_nyquist_rejection(self):
        audio=AudioData('low',None,30000,np.zeros(1000,np.float32))
        with self.assertRaises(ValueError):
            detect_usv(audio)

    def test_tile_connectivity(self):
        x=np.zeros((10,5),bool)
        x[2,:]=True
        x[7,:]=True
        prev,active,done=_connect_tiles(x,0,0,np.zeros(10,dtype=int),{},3)
        self.assertEqual(len(active),2)
        self.assertEqual(done,[])
        y=np.zeros((10,5),bool)
        y[3,:2]=True  # diagonal adjacency across tile boundary
        y[7,:3]=True
        prev,active,done=_connect_tiles(y,5,0,prev,active,3)
        self.assertEqual(active,{})
        self.assertEqual(sorted(done),[(0,6,2,3),(0,7,7,7)])


if __name__ == '__main__':
    unittest.main()
