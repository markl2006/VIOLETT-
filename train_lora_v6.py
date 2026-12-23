"""Train adapter 6 on 190 examples, with all five families in each update."""

import train_lora_v3 as pipeline
import train_lora_v5 as v5
from train_lora_v4 import balanced_batches, load_balanced

TRAIN_SETS = (("fixtures_train_v5", 60), *v5.TRAIN_SETS)
LEARNING_RATE = 5e-5
# Two passes give 76 updates, close to v5's 78, with less repetition per example.
EPOCHS = 2
TARGET = "violett-adapter-6:latest"
GGUF = "violett-adapter-6-Q4_K_M.gguf"


def read_examples(repo):
    return load_balanced(repo, TRAIN_SETS, 38)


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
        output_dir="adapter-out-v6",
    )


if __name__ == "__main__":
    main()
