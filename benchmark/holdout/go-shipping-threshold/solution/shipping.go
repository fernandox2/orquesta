package shipping

const (
	FreeShippingThreshold = 7500
	FlatRate              = 499
)

func Cost(subtotalCents int) int {
	if subtotalCents >= FreeShippingThreshold {
		return 0
	}
	return FlatRate
}
