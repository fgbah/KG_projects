#!/usr/bin/env python3
"""Optional local LoRA SFT trainer. Install training/requirements.txt first."""
import json
import os
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from torch.utils.data import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments


class CashflowDataset(Dataset):
    def __init__(self, path, tokenizer, max_length=1024):
        self.rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
        self.tokenizer, self.max_length = tokenizer, max_length

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, idx):
        messages = self.rows[idx]["messages"]
        prompt_messages = messages[:-1]
        prompt = self.tokenizer.apply_chat_template(prompt_messages, tokenize=False, add_generation_prompt=True)
        full = self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)
        prefix_ids = self.tokenizer(prompt, add_special_tokens=False, truncation=True, max_length=self.max_length)["input_ids"]
        full_ids = self.tokenizer(full, add_special_tokens=False, truncation=True, max_length=self.max_length)["input_ids"]
        labels = [-100] * min(len(prefix_ids), len(full_ids)) + full_ids[len(prefix_ids):]
        labels = labels[:self.max_length]
        return {"input_ids": torch.tensor(full_ids, dtype=torch.long),
                "attention_mask": torch.ones(len(full_ids), dtype=torch.long),
                "labels": torch.tensor(labels, dtype=torch.long)}


class PadCollator:
    def __init__(self, tokenizer): self.tokenizer = tokenizer
    def __call__(self, rows):
        width = max(len(r["input_ids"]) for r in rows)
        pad = self.tokenizer.pad_token_id
        out = {"input_ids": [], "attention_mask": [], "labels": []}
        for r in rows:
            n = width - len(r["input_ids"])
            out["input_ids"].append(torch.nn.functional.pad(r["input_ids"], (0,n), value=pad))
            out["attention_mask"].append(torch.nn.functional.pad(r["attention_mask"], (0,n), value=0))
            out["labels"].append(torch.nn.functional.pad(r["labels"], (0,n), value=-100))
        return {k: torch.stack(v) for k,v in out.items()}


def main():
    base = os.environ["BASE_MODEL"]
    train_file = os.getenv("TRAIN_FILE", "training/cashflow_train.jsonl")
    output = os.getenv("ADAPTER_OUT", "training/adapter")
    tokenizer = AutoTokenizer.from_pretrained(base)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype="auto", device_map="auto")
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=.05,
                         target_modules=["q_proj","k_proj","v_proj","o_proj"], task_type="CAUSAL_LM"))
    dataset = CashflowDataset(train_file, tokenizer)
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    args = TrainingArguments(output_dir=output, num_train_epochs=2, per_device_train_batch_size=1,
        gradient_accumulation_steps=8, learning_rate=2e-4, logging_steps=5, save_strategy="epoch",
        report_to="none", fp16=torch.cuda.is_available() and not use_bf16, bf16=use_bf16)
    Trainer(model=model, args=args, train_dataset=dataset, data_collator=PadCollator(tokenizer)).train()
    model.save_pretrained(output)
    tokenizer.save_pretrained(output)
    print(f"Saved LoRA adapter to {output}. Evaluate before registering or serving it.")


if __name__ == "__main__": main()
