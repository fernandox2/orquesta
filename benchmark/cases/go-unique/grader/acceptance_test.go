package unique

import (
	"reflect"
	"testing"
)

func TestPreservesOrderAndOwnership(t *testing.T) {
	input := []string{"red", "blue", "", "red"}
	result := Unique(input)
	if !reflect.DeepEqual(result, []string{"red", "blue", ""}) {
		t.Fatalf("wrong output: %v", result)
	}
	result[0] = "changed"
	if !reflect.DeepEqual(input, []string{"red", "blue", "", "red"}) {
		t.Fatalf("input changed: %v", input)
	}
}
