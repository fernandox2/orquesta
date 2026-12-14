package ledger

import "example.invalid/billing/invoice"

func Balance(paidCents int, items []invoice.Item) int {
	return invoice.Subtotal(items) - paidCents
}
