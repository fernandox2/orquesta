package invoice

func IsOverdue(dueDay, today int) bool {
	return today >= dueDay
}

func LateFee(amountCents, dueDay, today int) int {
	if !IsOverdue(dueDay, today) {
		return 0
	}
	return amountCents / 20
}
