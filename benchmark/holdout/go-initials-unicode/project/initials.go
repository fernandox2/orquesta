package names

import "strings"

func Initials(name string) string {
	var out strings.Builder
	for _, word := range strings.Split(name, " ") {
		out.WriteString(strings.ToUpper(string(word[0])))
	}
	return out.String()
}
