"""Train adapter 7 on six training sets, excluding retention and both held-out sets."""

import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    # Direct invocation from the training PC must find the shared root recipes.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import train_lora_v3 as pipeline
from train_lora_v4 import balanced_batches, load_balanced

TRAIN_SETS = (
    ("fixtures_train_v5", 60),
    ("fixtures_train_v6", 50),
    ("fixtures_train_v4", 40),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v2", 30),
    ("fixtures_train", 10),
)
LEARNING_RATE = 5e-5
EPOCHS = 2
TARGET = "violett-adapter-7:latest"
GGUF = "violett-adapter-7-Q4_K_M.gguf"


def read_examples(repo):
    return load_balanced(repo, TRAIN_SETS, 46)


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
        output_dir="adapter-out-v7",
        expected_prompts=230,
    )


if __name__ == "__main__":
    main()
