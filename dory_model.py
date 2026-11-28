import torch
import torch.nn as nn
from torch.nn import functional as F


class DoryConfig:
    vocab_size = 256
    block_size = 128
    n_embd = 128
    n_head = 4
    n_layer = 4
    dropout = 0.1


class CausalSelfAttention(nn.Module):
    def __init__(self, config):
        super().__init__()

        self.attention = nn.MultiheadAttention(
            config.n_embd,
            config.n_head,
            dropout=config.dropout,
            batch_first=True
        )

        self.register_buffer(
            "mask",
            torch.triu(
                torch.ones(config.block_size, config.block_size),
                diagonal=1
            ).bool()
        )

    def forward(self, x):
        length = x.size(1)
        mask = self.mask[:length, :length]

        output, _ = self.attention(
            x, x, x,
            attn_mask=mask,
            need_weights=False
        )

        return output


class TransformerBlock(nn.Module):
    def __init__(self, config):
        super().__init__()

        self.norm1 = nn.LayerNorm(config.n_embd)
        self.attention = CausalSelfAttention(config)

        self.norm2 = nn.LayerNorm(config.n_embd)

        self.mlp = nn.Sequential(
            nn.Linear(config.n_embd, 4 * config.n_embd),
            nn.GELU(),
            nn.Linear(4 * config.n_embd, config.n_embd),
            nn.Dropout(config.dropout)
        )

    def forward(self, x):
        x = x + self.attention(self.norm1(x))
        x = x + self.mlp(self.norm2(x))
        return x


class DoryModel(nn.Module):
    def __init__(self, config=None):
        super().__init__()

        self.config = config or DoryConfig()

        self.token_embedding = nn.Embedding(
            self.config.vocab_size,
            self.config.n_embd
        )

        self.position_embedding = nn.Embedding(
            self.config.block_size,
            self.config.n_embd
        )

        self.blocks = nn.Sequential(
            *[
                TransformerBlock(self.config)
                for _ in range(self.config.n_layer)
            ]
        )

        self.final_norm = nn.LayerNorm(self.config.n_embd)

        self.output_head = nn.Linear(
            self.config.n_embd,
            self.config.vocab_size,
            bias=False
        )

    def forward(self, tokens, targets=None):
        batch, length = tokens.shape

        positions = torch.arange(
            length,
            device=tokens.device
        )

        x = (
            self.token_embedding(tokens)
            + self.position_embedding(positions)
        )

        x = self.blocks(x)
        x = self.final_norm(x)

        logits = self.output_head(x)

        loss = None

        if targets is not None:
            loss = F.cross_entropy(
                logits.reshape(-1, logits.size(-1)),
                targets.reshape(-1)
            )

        return logits, loss


if __name__ == "__main__":
    model = DoryModel()

    test_input = torch.randint(
        0, 256, (2, 32)
    )

    logits, loss = model(test_input, test_input)

    print("Dory model initialized")
    print("Parameters:", sum(p.numel() for p in model.parameters()))
    print("Output shape:", logits.shape)
    print("Test loss:", loss.item())
