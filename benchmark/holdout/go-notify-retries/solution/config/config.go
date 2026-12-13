package config

import (
	"bufio"
	"fmt"
	"strconv"
	"strings"
)

type Config struct {
	Host    string
	Timeout int
	Retries int
}

func Parse(text string) (Config, error) {
	cfg := Config{Timeout: 30}
	scanner := bufio.NewScanner(strings.NewReader(text))
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			return Config{}, fmt.Errorf("invalid line %q", line)
		}
		key, value = strings.TrimSpace(key), strings.TrimSpace(value)
		switch key {
		case "host":
			cfg.Host = value
		case "timeout":
			n, err := strconv.Atoi(value)
			if err != nil || n <= 0 {
				return Config{}, fmt.Errorf("invalid timeout %q", value)
			}
			cfg.Timeout = n
		case "retries":
			n, err := strconv.Atoi(value)
			if err != nil || n < 0 {
				return Config{}, fmt.Errorf("invalid retries %q", value)
			}
			cfg.Retries = n
		default:
			return Config{}, fmt.Errorf("unknown key %q", key)
		}
	}
	return cfg, scanner.Err()
}
