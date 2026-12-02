"""NVIDIA Nemotron embeddings for Daybreak's SloopDB vector queries."""

import json
from urllib.request import Request, urlopen

MODEL = "nvidia/Nemotron-3.5-Embed-1B-BF16"
MODEL_REVISION = "e24ca1e346bcc53572bd7bdc02b3e8ebf66c197c"
SERVED_MODEL = f"{MODEL}@{MODEL_REVISION}"
DIMENSION = 2048
VECTOR_FIELD = "embedding"
VECTOR_WINDOW = 120
MODEL_SPEC = {"model": MODEL, "revision": MODEL_REVISION, "dimension": DIMENSION}


class Encoder:
    def __init__(self, endpoint):
        import numpy as np

        self.np = np
        self.endpoint = endpoint.rstrip("/")
        with urlopen(self.endpoint + "/v1/models", timeout=10) as response:
            models = json.load(response)["data"]
        if not any(model["id"] == SERVED_MODEL for model in models):
            raise ValueError(f"Embedding endpoint does not serve {SERVED_MODEL}")

    def encode(self, texts, *, input_type="document"):
        request = Request(
            self.endpoint + "/v2/embed",
            data=json.dumps(
                {
                    "model": SERVED_MODEL,
                    "input_type": input_type,
                    "embedding_types": ["float"],
                    "truncate": "END",
                    "inputs": [
                        {"content": [{"type": "text", "text": text}]} for text in texts
                    ],
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(
            request, timeout=120 if input_type == "document" else 10
        ) as response:
            embedding = json.load(response)["embeddings"]["float"]
        np = self.np
        vectors = np.asarray(embedding, dtype=np.float32)
        if vectors.shape != (len(texts), DIMENSION) or not np.isfinite(vectors).all():
            raise ValueError("Invalid Nemotron embedding output")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if (norms == 0).any() or not np.isfinite(norms).all():
            raise ValueError("Nemotron returned an invalid vector norm")
        return vectors / norms

    def query(self, text):
        return self.encode([text], input_type="query")[0].tolist()


class VectorRelease:
    def __init__(self, root):
        import numpy as np

        self.manifest = json.loads((root / "manifest.json").read_text())
        identities = json.loads((root / "ids.json").read_text())
        self.index = {identity: offset for offset, identity in enumerate(identities)}
        self.vectors = np.load(root / "vectors.npy", mmap_mode="r", allow_pickle=False)
        if (
            any(self.manifest.get(key) != value for key, value in MODEL_SPEC.items())
            or not len(self.index) == len(identities) == self.manifest["rows"]
            or self.vectors.shape != (len(identities), DIMENSION)
            or self.vectors.dtype != np.float32
        ):
            raise ValueError("Invalid Daybreak Nemotron vector release")
        self.used = set()

    def batch(self, identities):
        self.used.update(identities)
        return (
            self.vectors[[self.index[key] for key in identities]]
            .astype("<f4", copy=False)
            .tobytes()
        )
