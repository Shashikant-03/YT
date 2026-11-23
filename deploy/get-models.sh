#!/bin/sh
# Free offline models: YAMNet (music/speech detector, Apache-2.0) and Kokoro (voice, Apache-2.0).
# faster-whisper downloads its own model on first use.
set -e
cd "$(dirname "$0")/.." && mkdir -p models && cd models
get() { [ -s "$1" ] && return 0; curl -fL --retry 3 -o "$1.part" "$2" && mv "$1.part" "$1"; }
get yamnet.tflite https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite
get voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
get kokoro-v1.0.int8.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
ls -la
