package names

import "testing"

func TestAcceptanceInitialsCases(t *testing.T) {
	cases := []struct {
		input string
		want  string
	}{
		{"ada lovelace", "AL"},
		{"élodie  de la fontaine", "ÉDLF"},
		{"Ünal Öz", "ÜÖ"},
		{"álvaro núñez", "ÁN"},
		{"  ada\tlovelace\n", "AL"},
		{"李 小龍", "李小"},
		{"cher", "C"},
		{"", ""},
		{"   \t ", ""},
	}
	for _, c := range cases {
		if got := Initials(c.input); got != c.want {
			t.Fatalf("Initials(%q) = %q, want %q", c.input, got, c.want)
		}
	}
}
