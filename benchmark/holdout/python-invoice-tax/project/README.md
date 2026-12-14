# invoice

Totals an invoice. Each item is `<price in cents>:<quantity>`.

```sh
python cli.py 1000:2 500:1
python cli.py --currency EUR 1000:2
```

Options:

- `--currency CODE`: currency code printed after the total (default `USD`).
