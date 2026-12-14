package ledger

import (
	"testing"

	"example.invalid/billing/invoice"
)

func TestBalance(t *testing.T) {
	items := []invoice.Item{{"book", 1200, 1}}
	if got := Balance(200, items); got != 1000 {
		t.Fatalf("unexpected balance %d", got)
	}
}
