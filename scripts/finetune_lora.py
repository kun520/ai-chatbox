"""Supervised LoRA fine-tuning for an instruction dataset in JSONL format."""
from __future__ import annotations

import argparse

from datasets import load_dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer
from trl import SFTConfig, SFTTrainer


def format_example(example: dict) -> str:
    """Expected JSONL fields: instruction, optional input, output."""
    user = f"{example['instruction']}\n{example.get('input', '')}".strip()
    return f"<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n{example['output']}<|im_end|>"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="Hugging Face base-model name/path")
    parser.add_argument("--dataset", default="data/train.jsonl")
    parser.add_argument("--output", default="artifacts/lora-adapter")
    parser.add_argument("--epochs", type=float, default=3)
    args = parser.parse_args()

    tokenizer = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    tokenizer.pad_token = tokenizer.pad_token or tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(args.model, device_map="auto", trust_remote_code=True)
    dataset = load_dataset("json", data_files=args.dataset, split="train").map(lambda row: {"text": format_example(row)})
    trainer = SFTTrainer(
        model=model,
        train_dataset=dataset,
        processing_class=tokenizer,
        peft_config=LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM"),
        args=SFTConfig(output_dir=args.output, num_train_epochs=args.epochs, per_device_train_batch_size=1, gradient_accumulation_steps=8, learning_rate=2e-4, logging_steps=5, save_strategy="epoch", report_to="none", max_length=2048),
    )
    trainer.train()
    trainer.save_model(args.output)
    tokenizer.save_pretrained(args.output)


if __name__ == "__main__":
    main()
