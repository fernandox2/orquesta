package report

import (
	"fmt"

	"example.invalid/billing/invoice"
)

func Summary(items []invoice.Item) string {
	return fmt.Sprintf("%d items, %d cents", len(items), invoice.Subtotal(items))
}
