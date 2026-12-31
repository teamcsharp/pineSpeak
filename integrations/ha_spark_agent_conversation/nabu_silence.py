"""When a dictation to the Nabu is over: Home Assistant asks after every piece of sound whether to go on listening.

Its own rule adds up all pauses until somebody has spoken for a while without the shortest gap, so a few breaths ended a
dictation. Here every silence is counted from its own beginning, and PineSpeak is told of it while it lasts.
"""
from __future__ import annotations

from collections.abc import Callable


class DictationEnd:
    """Takes the place of Home Assistant's VoiceCommandSegmenter; `process` returns False once, at the end."""

    BEGIN_SECONDS = 0.3  # of speech before anything counts as a dictation
    LEAST_SECONDS = 1.0
    PAUSE_SECONDS = 0.6  # shorter is a gap between words: nobody is told
    GO_ON_SECONDS = 0.12  # of speech that ends a pause; less is a click
    GO_ON_OVER_MUSIC = 0.3
    BEGIN_THRESHOLD = 0.2
    THRESHOLD = 0.38
    OVER_MUSIC = 0.7  # the computer's music reaches the microphone too

    def __init__(
        self,
        silence_seconds: float,
        timeout_seconds: float,
        tell: Callable[[float | None], None] = lambda quiet: None,
        music: Callable[[], float | None] = lambda: None,
    ) -> None:
        self.silence_seconds, self.timeout_seconds = silence_seconds, timeout_seconds
        self._tell, self._music = tell, music
        self.finished = self.timed_out = False
        self.last_quiet = 0.0
        self.reset()

    def reset(self) -> None:
        self.in_command = self.paused = False
        self.quiet = self.speech = self.total = self.command = 0.0

    def process(self, chunk_seconds: float, speech_probability: float | None) -> bool:
        self.timed_out = self.finished = False
        self.total += chunk_seconds
        if self.total >= self.timeout_seconds - 1e-6:
            self.reset()
            self.timed_out = True
            return False
        heard = speech_probability or 0.0
        if not self.in_command:
            self.speech = self.speech + chunk_seconds if heard > self.BEGIN_THRESHOLD else max(0.0, self.speech - chunk_seconds)
            if self.speech >= self.BEGIN_SECONDS - 1e-6:
                self.in_command, self.command, self.speech, self.quiet = True, self.speech, 0.0, 0.0
            return True
        self.command += chunk_seconds
        self.quiet += chunk_seconds
        begins = self._music()
        music = begins is not None and self.quiet >= begins
        if heard > (self.OVER_MUSIC if music else self.THRESHOLD):
            self.speech += chunk_seconds
            if not self.paused or self.speech >= (self.GO_ON_OVER_MUSIC if music else self.GO_ON_SECONDS) - 1e-6:
                self.quiet = 0.0
                if self.paused:
                    self.paused = False
                    self._tell(None)
        else:
            self.speech = max(0.0, self.speech - chunk_seconds)
        if not self.paused and self.quiet >= self.PAUSE_SECONDS:
            self.paused, self.speech = True, 0.0
            self._tell(self.quiet)
        if self.quiet >= self.silence_seconds - 1e-6 and self.command >= self.LEAST_SECONDS:
            self.last_quiet = self.quiet
            self.reset()
            self.finished = True
            return False
        return True
