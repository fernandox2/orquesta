package shipping

const (
	FreeShippingThreshold = 5000
	FlatRate              = 499
)

func Cost(subtotalCents int) int {
	if subtotalCents >= FreeShippingThreshold {
		return 0
	}
	return FlatRate
}
