"""Make the IVR "Hear" samples once, with Amazon Polly (the same voices Plivo speaks with on a real call).

Writes one small MP3 per voice and language into vocalis-web/public/ivr-voices/, which are then committed and served as plain files:
hearing a voice in the app never costs anything and never calls AWS or Plivo.

Run once (needs AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY for a user allowed polly:SynthesizeSpeech):
    set -a && source api/.env && set +a && python scripts/make_ivr_voice_samples.py
Already-made files are skipped, so running it again only makes what is missing (e.g. after adding a voice).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

from api.product.ivr import VOICES  # noqa: E402

OUT = ROOT / "vocalis-web" / "public" / "ivr-voices"
TEXT = {
    "hi-IN": "नमस्ते, कॉल करने के लिए धन्यवाद। सेल्स के लिए 1 दबाएँ, सपोर्ट के लिए 2 दबाएँ।",
    "en": "Hello, thanks for calling. Press 1 for sales, or press 2 for support.",
}


def main() -> int:
    polly = boto3.client("polly", region_name="us-east-1")  # every voice in the list, standard and neural, is offered here
    OUT.mkdir(parents=True, exist_ok=True)
    made = 0
    for v in VOICES:
        name = v["id"].split(".", 1)[1]
        for lang in v["languages"]:
            path = OUT / f"{v['id']}_{lang}.mp3"
            if path.exists():
                continue
            text = TEXT.get(lang, TEXT["en"])
            audio = None
            for engine in ("standard", "neural"):  # the phone network uses the standard voice when there is one
                try:
                    r = polly.synthesize_speech(Text=text, VoiceId=name, LanguageCode=lang, Engine=engine, OutputFormat="mp3", SampleRate="22050")
                    audio = r["AudioStream"].read()
                    break
                except ClientError as e:
                    last = e
            if audio is None:
                print(f"  could not make {path.name}: {last}")
                continue
            path.write_bytes(audio)
            made += 1
            print(f"  made {path.name} ({len(audio) // 1024} KB)")
    print(f"done: {made} new sample(s) in {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
