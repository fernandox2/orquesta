package money

func Split(total, parts int) []int {
	if parts == 0 {
		return nil
	}
	base := total / parts
	remainder := total - base*parts
	step := 1
	if remainder < 0 {
		step = -1
		remainder = -remainder
	}
	shares := make([]int, parts)
	for i := range shares {
		shares[i] = base
		if i < remainder {
			shares[i] += step
		}
	}
	return shares
}
