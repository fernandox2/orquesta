# billing

Small helpers for invoices.

```go
items := []invoice.Item{{"pen", 150, 2}}
cents := invoice.Subtotal(items)
```

`invoice.Subtotal` adds up price times quantity for every item. Taxes and
discounts are not included.
