package invoice

type Item struct {
	Name       string
	PriceCents int
	Quantity   int
}

func Subtotal(items []Item) int {
	total := 0
	for _, item := range items {
		total += item.PriceCents * item.Quantity
	}
	return total
}
