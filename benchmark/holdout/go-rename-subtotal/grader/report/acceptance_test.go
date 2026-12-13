package report

import (
	"testing"

	"example.invalid/billing/invoice"
)

func TestAcceptanceSummaryKeepsBehavior(t *testing.T) {
	items := []invoice.Item{{"pen", 150, 2}, {"book", 1200, 1}}
	if got := Summary(items); got != "2 items, 1500 cents" {
		t.Fatalf("Summary = %q", got)
	}
}
