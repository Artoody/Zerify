from functools import lru_cache
import re


@lru_cache(maxsize=1)
def load(folder):
    import ctranslate2
    import sentencepiece
    codec = sentencepiece.SentencePieceProcessor(model_file=str(folder / "sentencepiece.model"))
    model = ctranslate2.Translator(str(folder / "model"), device="cpu", intra_threads=4)
    return codec, model


def translate(root, text, target):
    english = target == "English"
    if not re.search("[آ-ی]" if english else "[a-zA-Z]", text):
        return text
    pair = "fa_en" if english else "en_fa"
    codec, model = load(root / "TinyASR" / "translate" / f"translate-{pair}-1_5")
    chunks = []
    for sentence in re.split(r"(?<=[.!?؟])\s+", text):
        tokens = codec.encode(sentence, out_type=str)
        chunks.extend(tokens[i:i+180] for i in range(0, len(tokens), 180))
    results = model.translate_batch(chunks, beam_size=3, max_decoding_length=400)
    return " ".join(codec.decode(result.hypotheses[0]) for result in results).strip()
