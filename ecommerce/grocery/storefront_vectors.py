"""Local BGE embeddings for Daybreak's SloopDB vector queries."""

import hashlib
import os
from pathlib import Path

MODEL = "BAAI/bge-small-en-v1.5"
MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
DIMENSION = 384
VECTOR_FIELD = "embedding"
VECTOR_WINDOW = 120
MODEL_FILES = ("model_optimized.onnx", "tokenizer.json")


def fingerprint(root):
    output = {}
    for name in MODEL_FILES:
        with (Path(root) / name).open("rb") as stream:
            output[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return output


class Encoder:
    def __init__(self, root, threads=None):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.hashes = fingerprint(root)
        self.tokenizer = Tokenizer.from_file(str(root / MODEL_FILES[1]))
        self.tokenizer.enable_truncation(max_length=96)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or max(1, (os.cpu_count() or 2) // 2)
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(root / MODEL_FILES[0]),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.inputs = {item.name for item in self.session.get_inputs()}

    def encode(self, texts):
        np = self.np
        encoded = self.tokenizer.encode_batch(texts)
        supplied = {
            "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
            "attention_mask": np.asarray(
                [item.attention_mask for item in encoded], dtype=np.int64
            ),
            "token_type_ids": np.asarray(
                [item.type_ids for item in encoded], dtype=np.int64
            ),
        }
        result = self.session.run(None, {name: supplied[name] for name in self.inputs})[
            0
        ]
        vectors = result[:, 0] if result.ndim == 3 else result
        norm = np.linalg.norm(vectors, axis=1, keepdims=True)
        if (
            vectors.shape != (len(texts), DIMENSION)
            or not np.isfinite(vectors).all()
            or (norm == 0).any()
        ):
            raise ValueError("Invalid embedding output")
        return (vectors / norm).astype(np.float32)

    def query(self, text):
        prompt = f"Represent this sentence for searching relevant passages: {text}"
        return self.encode([prompt])[0].tolist()


class VectorRelease:
    def __init__(self, root):
        import json

        import numpy as np

        self.manifest = json.loads((root / "manifest.json").read_text())
        identities = json.loads((root / "ids.json").read_text())
        self.index = {identity: offset for offset, identity in enumerate(identities)}
        self.vectors = np.load(root / "vectors.npy", mmap_mode="r", allow_pickle=False)
        if (
            self.manifest["model"] != MODEL
            or self.manifest["revision"] != MODEL_REVISION
            or self.manifest["dimension"] != DIMENSION
            or not len(self.index) == len(identities) == self.manifest["rows"]
            or self.vectors.shape != (len(identities), DIMENSION)
            or self.vectors.dtype != np.float32
        ):
            raise ValueError("Invalid Daybreak vector release")
        self.used = set()

    def batch(self, identities):
        self.used.update(identities)
        return (
            self.vectors[[self.index[key] for key in identities]]
            .astype("<f4", copy=False)
            .tobytes()
        )
