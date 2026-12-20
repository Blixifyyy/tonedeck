"""Mic level meter: reads a few kHz of mono audio from `parec` in a thread."""
import array
import math
import subprocess
import threading


class LevelMeter:
    RATE = 16000
    CHUNK = 512  # samples, ~32 ms

    def __init__(self, on_level):
        self.on_level = on_level   # called from the reader thread with dBFS (float)
        self.proc = None
        self.source = None

    def start(self, source):
        if source == self.source and self.proc and self.proc.poll() is None:
            return
        self.stop()
        if not source:
            return
        self.source = source
        try:
            self.proc = subprocess.Popen(
                ["parec", f"--device={source}", "--format=s16le", "--channels=1",
                 f"--rate={self.RATE}", "--raw", "--latency-msec=30",
                 "--client-name=tonedeck-meter", "--stream-name=Level meter"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            self.proc = None
            return
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        nbytes = self.CHUNK * 2
        while True:
            data = proc.stdout.read(nbytes)
            if not data or len(data) < 2:
                break
            samples = array.array("h", data[: len(data) // 2 * 2])
            peak = max(abs(min(samples)), abs(max(samples))) / 32768.0
            self.on_level(20 * math.log10(peak) if peak > 1e-5 else -100.0)

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.source = None
