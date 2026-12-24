"""Train, merge and import a versioned Q4_K_M adapter into local Ollama."""

import sys
from pathlib import Path


def main(argv=None):
    import train_lora_v3
    import train_lora_v4
    import train_lora_v5
    import train_lora_v6
    import train_lora_v8
    from benchmarks.phase_1_adapter import train_lora_v7, train_lora_v10, train_lora_v11

    recipes = {
        3: train_lora_v3,
        4: train_lora_v4,
        5: train_lora_v5,
        6: train_lora_v6,
        7: train_lora_v7,
        8: train_lora_v8,
        10: train_lora_v10,
        11: train_lora_v11,
    }
    parser = train_lora_v3.argument_parser(__doc__)
    parser.add_argument(
        "--version",
        required=True,
        type=int,
        choices=recipes,
        help="Training recipe and adapter tag",
    )
    parser.add_argument(
        "--family", choices=train_lora_v10.FAMILIES, help="Required for v10 and v11"
    )
    args = parser.parse_args(argv)
    if (args.version in (10, 11)) != (args.family is not None):
        parser.error("Only v10 and v11 accept --family and both require it")
    if args.epochs is not None and args.epochs <= 0:
        parser.error("--epochs must be positive")
    if not args.check_only and not (args.llama_cpp and args.quantizer):
        parser.error("--llama-cpp and --quantizer are required for export")
    recipes[args.version].main(args)


if __name__ == "__main__":
    # Import the recipes from the same checkout even when invoked from another directory.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    main()
