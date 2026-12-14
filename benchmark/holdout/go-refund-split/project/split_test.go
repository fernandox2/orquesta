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
