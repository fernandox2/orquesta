package text

import (
	"reflect"
	"testing"
)

func TestWrapGreedy(t *testing.T) {
	got := Wrap("the quick brown fox", 9)
	if want := []string{"the quick", "brown fox"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestWrapLongWordAndBlankInput(t *testing.T) {
	got := Wrap("a extraordinarily b", 5)
	if want := []string{"a", "extraordinarily", "b"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
	if got := Wrap("  \n", 5); len(got) != 0 {
		t.Fatalf("expected no lines, got %q", got)
	}
}
