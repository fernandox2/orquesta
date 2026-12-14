package money

import (
	"reflect"
	"testing"
)

func TestAcceptanceSplitDistributesRemainder(t *testing.T) {
	cases := []struct {
		total, parts int
		want         []int
	}{
		{900, 3, []int{300, 300, 300}},
		{10, 3, []int{4, 3, 3}},
		{11, 3, []int{4, 4, 3}},
		{-10, 3, []int{-4, -3, -3}},
		{-11, 3, []int{-4, -4, -3}},
		{2, 5, []int{1, 1, 0, 0, 0}},
		{-2, 5, []int{-1, -1, 0, 0, 0}},
		{0, 3, []int{0, 0, 0}},
		{7, 1, []int{7}},
	}
	for _, c := range cases {
		if got := Split(c.total, c.parts); !reflect.DeepEqual(got, c.want) {
			t.Fatalf("Split(%d, %d) = %v, want %v", c.total, c.parts, got, c.want)
		}
	}
}

func TestAcceptanceSplitSharesSumToTotal(t *testing.T) {
	for total := -50; total <= 50; total++ {
		for parts := 1; parts <= 7; parts++ {
			sum := 0
			for _, share := range Split(total, parts) {
				sum += share
			}
			if sum != total {
				t.Fatalf("Split(%d, %d) sums to %d", total, parts, sum)
			}
		}
	}
}

func TestAcceptanceSplitWithoutParts(t *testing.T) {
	for _, parts := range []int{0, -1, -3} {
		if got := Split(100, parts); got != nil {
			t.Fatalf("Split(100, %d) = %v, want nil", parts, got)
		}
	}
}
