"""
interfaces/voice_input.py

Native offline voice interaction module for Echo.
Uses Windows SAPI (Speech API) via COM for offline speech-to-text recognition,
with graceful degradation when microphones or speech engines are unavailable.
"""

import threading
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal


class VoiceInputManager(QObject):
    """
    Manages speech-to-text recording sessions for Echo.
    Runs recognition in a dedicated background worker thread and emits
    transcribed text safely onto the Qt main thread for user review.
    """

    text_recognized = Signal(str)
    state_changed = Signal(bool)       # True when listening, False when stopped
    error_occurred = Signal(str)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._is_listening = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    @property
    def is_listening(self) -> bool:
        return self._is_listening

    @staticmethod
    def is_available() -> bool:
        """Check if an audio input device and speech recognition engine are present."""
        try:
            from PySide6.QtMultimedia import QMediaDevices
            inputs = QMediaDevices.audioInputs()
            if not inputs:
                return False
        except Exception:
            pass

        try:
            import win32com.client
            cat = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
            cat.SetId(r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\AudioInput")
            return cat.EnumerateTokens().Count > 0
        except Exception:
            return False

    def toggle(self):
        """Toggle listening on or off."""
        if self._is_listening:
            self.stop_listening()
        else:
            self.start_listening()

    def start_listening(self):
        """Start capturing speech from the default microphone."""
        if self._is_listening:
            return

        self._stop_event.clear()
        self._is_listening = True
        self.state_changed.emit(True)

        self._thread = threading.Thread(
            target=self._recognition_worker,
            name="EchoVoiceRecognitionWorker",
            daemon=True
        )
        self._thread.start()

    def stop_listening(self):
        """Stop listening and cleanly terminate the recognition worker."""
        if not self._is_listening:
            return

        self._stop_event.set()
        self._is_listening = False
        self.state_changed.emit(False)

    def _recognition_worker(self):
        """Worker thread executing SAPI COM dictation and pumping messages."""
        try:
            import pythoncom
            import win32com.client
        except ImportError:
            self.error_occurred.emit("Windows COM speech components are not installed.")
            self._is_listening = False
            self.state_changed.emit(False)
            return

        pythoncom.CoInitialize()

        manager = self

        class SpeechSink:
            def OnRecognition(self, stream_number, stream_position, recognition_type, result):
                try:
                    phrase = result.PhraseInfo.GetText()
                    if phrase and phrase.strip():
                        manager.text_recognized.emit(phrase.strip())
                except Exception:
                    pass

            def OnHypothesis(self, stream_number, stream_position, result):
                # Real-time partial hypothesis could be surfaced if needed
                pass

        try:
            recognizer = win32com.client.Dispatch("SAPI.SpSharedRecognizer")
            context = recognizer.CreateRecoContext()
            grammar = context.CreateGrammar()
            grammar.DictationSetState(1)  # 1 = SGDSActive

            # Connect event sink
            events = win32com.client.WithEvents(context, SpeechSink)

            while not self._stop_event.is_set():
                pythoncom.PumpWaitingMessages()
                time.sleep(0.05)

            # Cleanup grammar before exit
            try:
                grammar.DictationSetState(0)  # Inactive
            except Exception:
                pass

        except Exception as exc:
            err_msg = str(exc)
            if "0x80045001" in err_msg or "not set" in err_msg.lower():
                self.error_occurred.emit("Microphone is not accessible or is muted.")
            else:
                self.error_occurred.emit("Speech recognition is unavailable right now.")
        finally:
            pythoncom.CoUninitialize()
            if self._is_listening:
                self._is_listening = False
                self.state_changed.emit(False)
