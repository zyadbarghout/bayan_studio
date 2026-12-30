# Bayān Studio

Transcribe recorded Islamic lectures, mostly in Arabic, and translate them into 23 languages. It is free, runs on your own computer, and works offline after the first use.

Add a video or paste a link, choose the languages, and get a transcript, translated subtitles, and a video with the subtitles in it.

**Quran verses and hadith are not left to the machine.** When a lecturer recites a whole verse that the program recognises, the caption gets the text of the Quran and a published human translation of it. Quoted hadith get their source and, where HadeethEnc has one, its reviewed translation. Everything uncertain is marked for a person to decide.

> [!IMPORTANT]
> The rest is machine work and it makes mistakes, sometimes in matters of belief and law. Have someone who knows both languages check a lecture before you publish it. The editor is built for that.

## Start

You need about 10 GB of free disk space, and 16 GB of memory is recommended. There is no account and no key.

**Windows:** [download this repository](https://github.com/zyadbarghout/bayan-studio/archive/refs/heads/main.zip), unpack it and double-click `Start-Bayan.cmd`.

**macOS and Linux:** install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run

```sh
git clone https://github.com/zyadbarghout/bayan-studio
cd bayan-studio
./start-bayan.sh
```

The page opens in your browser. The first lecture takes longer because the speech and translation models are downloaded then, about 8 GB. An interrupted download continues where it stopped.

## Use

1. **Add a lecture.** Choose a file or paste a link (YouTube and most video sites). Under *More options* you can name people and books that will be mentioned, so they are spelled correctly, or process only a part of the recording.
2. **Wait.** You can close the page, and even the program: it continues where it was.
3. **Check it.** *Needs a look* shows only the captions with something doubtful: words that were hard to hear, possible quotations, and verses that were quoted in part. Click a word or a time to hear it. Correct the Arabic or the translation in place. **Ctrl + Enter** marks a caption as checked and plays the next one.
4. **Download** subtitles (SRT, VTT), a transcript with the Arabic and the translation, or a video with the subtitles in it.

More languages can be added at any time without listening to the lecture again.

## Languages

English, German, French, Spanish, Portuguese, Italian, Dutch, Turkish, Russian, Urdu, Persian, Hindi, Bengali, Gujarati, Tamil, Telugu, Indonesian, Malay, Filipino, Vietnamese, Thai, Chinese and Japanese.

The lecture itself may also be in one of these languages. Finding Quran and hadith works only for Arabic speech.

## Speed

Measured on a laptop without a dedicated graphics card (Intel Core Ultra 5 235H), with clips of about 80 seconds: listening takes about as long as the recording, and each language takes a third to a half of that on top. An hour's lecture into one language should therefore take about an hour and a half. Leave it running and check it later.

An NVIDIA graphics card is used for listening when there is one. Translating uses most recent graphics cards, including those built into laptops.

## Accuracy

Measured with Bayān Studio on three short clips of real Friday sermons (314 words): 8 of 100 Arabic words differed from the published transcript, from 4 in the best clip to 10 in the others. That is a small sample of clear recordings. Expect more errors with echo, dialect or music, and measure on your own lectures before relying on it.

For translation, the local model Hy-MT2-7B was chosen after a blind comparison in [Islamic_transcription](https://github.com/zyadbarghout/Islamic_transcription), on 30 English passages: DeepL with context made 3 serious errors, Hy-MT2-7B made 6 and its smaller version 18. If you have a DeepL key you can enter it under *Settings*. The text of the transcript is then sent to DeepL. The free plan is enough for several lectures a month, and the local model takes over when it is used up.

How the rest is kept accurate:

- **Nothing is skipped silently.** Whisper sometimes leaves out speech or writes "subscribe to the channel" over it. Every stretch of speech that ended up without words is listened to again.
- **Whole thoughts are translated**, cut where the speaker pauses or a new clause begins, with the sentences before as context.
- **Terms stay the same** through the lecture. They are in [datasets/terminology](datasets/terminology), one per line, and easy to extend.
- **A verse counts as recognised** only when its wording matches closely. A weaker match is shown as a question and changes nothing until you answer it. The Arabic of a hadith is never replaced, because narrations differ.

## Telling speakers apart

For panels and question sessions, install the extra once (about 1 GB more), restart the program, then tick the box under *More options*:

```sh
uv sync --extra speakers
```

## Your data

Lectures are kept in the `data` folder, models in `models`. Nothing is uploaded, unless you add a DeepL key. The page is reachable only from your own computer. Deleting a lecture in the program deletes its files.

## What comes from where

| | |
|---|---|
| [Islamic_transcription](https://github.com/zyadbarghout/Islamic_transcription) (Bayān) | Finding Quran and hadith, the reviewed translations, glossary, translation model and prompts, phrase rules for Arabic, evaluation |
| [noScribe](https://github.com/kaixxx/noScribe) | Listening in a separate process, playing the audio behind each word, telling speakers apart, processing a part of a recording, a queue of recordings, working fully offline |
| New here | One simple page for both, the second listen, whole-thought captions, video links, 23 languages, subtitled videos |

Not taken over: live captions during a sermon and spoken translation from the first project, and the transcription style options for researchers from the second.

## Development

```sh
uv sync
uv run pytest
```

The tests need no models and take a few seconds. `bayan/pipeline.py` shows the whole path of a lecture and is the place to start reading.

## Licence

[GPL-3.0-or-later](LICENSE), because it builds on noScribe. The Quran text, translations, hadith collections and models have their own terms, listed in [NOTICE.md](NOTICE.md).
