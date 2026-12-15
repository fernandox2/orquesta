# inventory

Inventory and ordering for a small shop. Python 3.8+, standard library only.

```sh
python3 -m inventory --data-dir shop add-product MUG "Mug" 8.50 --category standard --stock 20
python3 -m inventory --data-dir shop add-customer "Ada" ada@example.invalid
python3 -m inventory --data-dir shop order C0001 --item MUG:2
python3 -m inventory --data-dir shop report
python3 -m unittest discover
```

Money is stored as integers in the currency's minor units. Settings come from
`settings.json` in the data directory, then `INVENTORY_*` environment
variables, then command-line flags.
