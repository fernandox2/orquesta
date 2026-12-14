package ledger

import (
	"testing"

	"example.invalid/billing/invoice"
)

func TestAcceptanceBalanceKeepsBehavior(t *testing.T) {
	items := []invoice.Item{{"pen", 150, 2}, {"book", 1200, 1}}
	if got := Balance(500, items); got != 1000 {
		t.Fatalf("Balance = %d, want 1000", got)
	}
	if got := Balance(1500, items); got != 0 {
		t.Fatalf("Balance = %d, want 0", got)
	}
}
