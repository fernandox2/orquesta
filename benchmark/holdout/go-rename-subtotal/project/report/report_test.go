package report

import (
	"testing"

	"example.invalid/billing/invoice"
)

func TestSummary(t *testing.T) {
	items := []invoice.Item{{"pen", 150, 2}}
	if got := Summary(items); got != "1 items, 300 cents" {
		t.Fatalf("unexpected summary %q", got)
	}
}
