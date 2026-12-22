"""Train adapter 5 on 130 examples with one example per family per update."""

import train_lora_v3 as pipeline
from train_lora_v4 import balanced_batches, load_balanced

TRAIN_SETS = (
    ("fixtures_train_v4", 40),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v2", 30),
    ("fixtures_train", 10),
    ("fixtures", 10),
)
LEARNING_RATE = 5e-5
EPOCHS = 3
TARGET = "violett-adapter-5:latest"
GGUF = "violett-adapter-5-Q4_K_M.gguf"


def read_examples(repo):
    return load_balanced(repo, TRAIN_SETS, 26)


def main(args=None):
    pipeline.run(
        args=args,
        description=__doc__,
        load_rows=read_examples,
        schedule=balanced_batches,
        learning_rate=LEARNING_RATE,
        epochs=EPOCHS,
        target=TARGET,
        gguf=GGUF,
        output_dir="adapter-out-v5",
    )


if __name__ == "__main__":
    main()
