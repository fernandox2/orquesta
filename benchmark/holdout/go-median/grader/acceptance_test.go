package stats

import (
	"reflect"
	"testing"
)

func TestAcceptanceMedianValues(t *testing.T) {
	cases := []struct {
		name  string
		input []float64
		want  float64
	}{
		{"empty", nil, 0},
		{"single", []float64{7}, 7},
		{"odd", []float64{5, 1, 3}, 3},
		{"even", []float64{4, 1, 3, 2}, 2.5},
		{"negative", []float64{-1, -5}, -3},
		{"duplicates", []float64{2, 2, 2, 9}, 2},
	}
	for _, c := range cases {
		if got := Median(c.input); got != c.want {
			t.Fatalf("%s: Median(%v) = %v, want %v", c.name, c.input, got, c.want)
		}
	}
}

func TestAcceptanceMedianDoesNotReorderInput(t *testing.T) {
	input := []float64{9, 1, 5, 3}
	Median(input)
	if !reflect.DeepEqual(input, []float64{9, 1, 5, 3}) {
		t.Fatalf("input was reordered: %v", input)
	}
}
