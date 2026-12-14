package names

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

func Initials(name string) string {
	var out strings.Builder
	for _, word := range strings.Fields(name) {
		first, _ := utf8.DecodeRuneInString(word)
		out.WriteRune(unicode.ToUpper(first))
	}
	return out.String()
}
