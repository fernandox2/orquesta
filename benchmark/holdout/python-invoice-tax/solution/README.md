# invoice

Totals an invoice. Each item is `<price in cents>:<quantity>`.

```sh
python cli.py 1000:2 500:1
python cli.py --currency EUR 1000:2
python cli.py --tax-percent 10 1000:2 500:1
```

Options:

- `--currency CODE`: currency code printed after the total (default `USD`).
- `--tax-percent N`: whole-number tax percentage added to the subtotal (default `0`).
