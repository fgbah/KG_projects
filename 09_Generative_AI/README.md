# Generative AI: Fine-Tuning and Multimodal Models

## Parameter-efficient fine-tuning with LoRA

**[`peft_lora_imdb.ipynb`](peft_lora_imdb.ipynb)** fine-tunes `bert-base-uncased` for movie-review sentiment using **LoRA** from Hugging Face PEFT. Instead of updating all of BERT's weights, it trains small low-rank matrices in the attention `query` and `value` layers plus the classification head.

| | |
|---|---|
| Trainable parameters | **296K of 110M (0.27%)** |
| Saved adapter size | about 1.9 MB, versus about 440 MB for a full BERT checkpoint |
| Data | 2,000 IMDB training reviews, 1,000 held-out test reviews, truncated to 128 tokens |
| Training | 2 epochs, learning rate 2e-4, CPU only (about 16 minutes) |
| Held-out accuracy | 69.4% after epoch 1 → **74.5% after epoch 2** |

The accuracy reflects the deliberately small setup: 2,000 reviews, 128 tokens and two epochs on CPU. Full-dataset LoRA fine-tuning of BERT on IMDB typically reaches around 90%. The point here is the efficiency: a useful classifier from training a quarter of a percent of the model.

The notebook was executed end to end (December 2026, torch 2.15, transformers 5.26, peft 0.22), and its saved outputs come from that run.

## CLIP: zero-shot and linear-probe classification

**[`clip_zero_shot_and_linear_probe.ipynb`](clip_zero_shot_and_linear_probe.ipynb)** uses OpenAI's CLIP (`ViT-B/32`) to label images from free text, rank the CIFAR-100 classes for a test image with no training, and fit a logistic-regression "linear probe" on frozen CLIP features. It follows the examples in the [openai/CLIP](https://github.com/openai/CLIP) README and has not been run here.
