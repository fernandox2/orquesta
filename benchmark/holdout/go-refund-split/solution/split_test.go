package money

import (
	"reflect"
	"testing"
)

func TestSplitEvenly(t *testing.T) {
	if got := Split(900, 3); !reflect.DeepEqual(got, []int{300, 300, 300}) {
		t.Fatalf("unexpected shares %v", got)
	}
}

func TestSplitDistributesRemainder(t *testing.T) {
	cases := []struct {
		total, parts int
		want         []int
	}{
		{10, 3, []int{4, 3, 3}},
		{-10, 3, []int{-4, -3, -3}},
		{2, 5, []int{1, 1, 0, 0, 0}},
	}
	for _, c := range cases {
		if got := Split(c.total, c.parts); !reflect.DeepEqual(got, c.want) {
			t.Fatalf("Split(%d, %d) = %v, want %v", c.total, c.parts, got, c.want)
		}
	}
}

func TestSplitWithoutParts(t *testing.T) {
	for _, parts := range []int{0, -1} {
		if got := Split(100, parts); got != nil {
			t.Fatalf("Split(100, %d) = %v, want nil", parts, got)
		}
	}
}
