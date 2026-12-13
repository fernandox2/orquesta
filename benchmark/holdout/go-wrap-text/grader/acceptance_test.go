package text

import (
	"reflect"
	"testing"
)

func TestAcceptanceWrapCases(t *testing.T) {
	cases := []struct {
		name  string
		text  string
		width int
		want  []string
	}{
		{"greedy", "the quick brown fox", 9, []string{"the quick", "brown fox"}},
		{"exact fit", "ab cd", 5, []string{"ab cd"}},
		{"one short", "ab cd", 4, []string{"ab", "cd"}},
		{"long word alone", "a extraordinarily b", 5, []string{"a", "extraordinarily", "b"}},
		{"repeated whitespace", "a   b\n\tc", 10, []string{"a b c"}},
		{"runes not bytes", "héllo wörld", 5, []string{"héllo", "wörld"}},
		{"runes fit", "héllo wö", 8, []string{"héllo wö"}},
	}
	for _, c := range cases {
		if got := Wrap(c.text, c.width); !reflect.DeepEqual(got, c.want) {
			t.Fatalf("%s: got %q, want %q", c.name, got, c.want)
		}
	}
}

func TestAcceptanceWrapBlankInput(t *testing.T) {
	for _, input := range []string{"", "   ", " \n\t"} {
		if got := Wrap(input, 10); len(got) != 0 {
			t.Fatalf("Wrap(%q) = %q, want no lines", input, got)
		}
	}
}
