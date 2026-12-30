# Credits and sources

Bayān Studio is free software under the [GNU GPL, version 3 or later](LICENSE). It builds on:

| Project | What is used here | Licence |
| --- | --- | --- |
| [Bayān / Islamic_transcription](https://github.com/zyadbarghout/Islamic_transcription) | Quran and hadith matching rules, Arabic normalisation, khutbah formulas, phrase boundaries, glossaries, translation prompts and evaluation results | the project owner's own work |
| [noScribe](https://github.com/kaixxx/noScribe) by Kai Dröge | The separate recognition process, the lecture queue, checking a transcript against its recording, speaker detection | GPL-3.0-or-later |

## Texts

| Text | Source | Terms |
| --- | --- | --- |
| Quran, Uthmani script | [Tanzil Project](https://tanzil.net), included unchanged | CC BY 3.0; the text may not be changed |
| Quran translations | [QuranEnc.com](https://quranenc.com), English included, others downloaded on first use | Free to use unchanged, with the source and version named. Footnote numbers are hidden in captions |
| Hadith (Arabic) | [quranlab/hadith](https://huggingface.co/datasets/quranlab/hadith), downloaded on first use | Attribution |
| Hadith translations | [HadeethEnc.com](https://hadeethenc.com) through the same dataset | Free to use unchanged, with attribution |

## Models, downloaded on first use

| Model | Used for | Licence |
| --- | --- | --- |
| [Cohere Transcribe 2.0](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) and its nano version, [converted](https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf) for transcribe.cpp | Speech recognition | Apache-2.0 |
| [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp) | Runs Cohere's models | MIT |
| [Whisper large-v3](https://huggingface.co/Systran/faster-whisper-large-v3) | Speech recognition in the languages Cohere's models do not know | MIT |
| [Hy-MT2-7B](https://huggingface.co/tencent/Hy-MT2-7B-GGUF) | Translation | Apache-2.0 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Runs the translation model | MIT |
| [Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) | Speaker labels (optional) | OpenMDW-1.1 |
