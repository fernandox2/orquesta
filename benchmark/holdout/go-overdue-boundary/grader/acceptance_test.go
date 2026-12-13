package invoice

import "testing"

func TestAcceptanceDueDayIsStillOnTime(t *testing.T) {
	if IsOverdue(10, 10) {
		t.Fatal("an invoice is not overdue on its due day")
	}
	if !IsOverdue(10, 11) {
		t.Fatal("an invoice is overdue the day after its due day")
	}
	if IsOverdue(10, 9) {
		t.Fatal("an invoice is not overdue before its due day")
	}
}

func TestAcceptanceNoLateFeeOnDueDay(t *testing.T) {
	if got := LateFee(10000, 10, 10); got != 0 {
		t.Fatalf("fee on due day = %d, want 0", got)
	}
	if got := LateFee(10000, 10, 11); got != 500 {
		t.Fatalf("fee the day after = %d, want 500", got)
	}
}
