package text

import (
	"strings"
	"unicode/utf8"
)

func Wrap(text string, width int) []string {
	lines := []string{}
	current := ""
	currentLen := 0
	for _, word := range strings.Fields(text) {
		wordLen := utf8.RuneCountInString(word)
		switch {
		case currentLen == 0:
			current, currentLen = word, wordLen
		case currentLen+1+wordLen <= width:
			current += " " + word
			currentLen += 1 + wordLen
		default:
			lines = append(lines, current)
			current, currentLen = word, wordLen
		}
	}
	if currentLen > 0 {
		lines = append(lines, current)
	}
	return lines
}
