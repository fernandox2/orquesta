package invoice

import "testing"

func TestOverdueAfterDueDay(t *testing.T) {
	if !IsOverdue(10, 12) {
		t.Fatal("expected overdue two days after the due day")
	}
	if IsOverdue(10, 5) {
		t.Fatal("expected on time before the due day")
	}
}

func TestLateFeeIsFivePercent(t *testing.T) {
	if got := LateFee(20000, 10, 15); got != 1000 {
		t.Fatalf("unexpected fee %d", got)
	}
}
