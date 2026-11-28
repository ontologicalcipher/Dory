import os
import torch
from dory_model import DoryModel, DoryConfig

torch.manual_seed(42)

# Load training text as byte values (0-255)
with open("data/train.txt", "rb") as f:
    raw_data = f.read()

data = torch.tensor(list(raw_data), dtype=torch.long)

# Split into training and validation data
split = int(0.9 * len(data))
train_data = data[:split]
val_data = data[split:]

config = DoryConfig()
model = DoryModel(config)

optimizer = torch.optim.AdamW(
    model.parameters(),
    lr=3e-4
)

block_size = 64
batch_size = 4
training_steps = 100


def get_batch(source):
    max_start = len(source) - block_size - 1

    positions = torch.randint(
        0,
        max_start,
        (batch_size,)
    )

    x = torch.stack([
        source[i:i + block_size]
        for i in positions
    ])

    y = torch.stack([
        source[i + 1:i + block_size + 1]
        for i in positions
    ])

    return x, y


def evaluate(source):
    model.eval()

    with torch.no_grad():
        x, y = get_batch(source)
        _, loss = model(x, y)

    model.train()
    return loss.item()


print("Starting Dory training...")
print("Training bytes:", len(train_data))
print("Validation bytes:", len(val_data))

model.train()

for step in range(training_steps):
    x, y = get_batch(train_data)

    logits, loss = model(x, y)

    optimizer.zero_grad()
    loss.backward()

    torch.nn.utils.clip_grad_norm_(
        model.parameters(),
        1.0
    )

    optimizer.step()

    if step % 10 == 0:
        val_loss = evaluate(val_data)

        print(
            f"Step {step:03d} | "
            f"train loss: {loss.item():.4f} | "
            f"validation loss: {val_loss:.4f}"
        )

os.makedirs("checkpoints", exist_ok=True)

torch.save(
    {
        "model_state_dict": model.state_dict(),
        "config": {
            "vocab_size": config.vocab_size,
            "block_size": config.block_size,
            "n_embd": config.n_embd,
            "n_head": config.n_head,
            "n_layer": config.n_layer,
            "dropout": config.dropout,
        },
    },
    "checkpoints/dory.pt"
)

print("Training complete.")
print("Saved model: checkpoints/dory.pt")
