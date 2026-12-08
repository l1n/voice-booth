"""The whisper models Booth uses (names only: importing this stays cheap)."""
VAD = "silero-v5.1.2"
ALL_MODELS = ("base.en", "small.en", VAD)          # live tracking, offline transcription, VAD
LIVE_PORT = 8911                                    # `booth rec`'s whisper-server on localhost
