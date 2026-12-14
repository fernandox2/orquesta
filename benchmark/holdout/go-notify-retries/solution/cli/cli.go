package cli

import (
	"errors"
	"flag"
	"io"

	"example.invalid/notify/config"
	"example.invalid/notify/sender"
)

func Run(args []string, configText string, transport sender.Transport) error {
	cfg, err := config.Parse(configText)
	if err != nil {
		return err
	}
	flags := flag.NewFlagSet("notify", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	host := flags.String("host", "", "override the configured host")
	retries := flags.Int("retries", -1, "override the configured retries")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *host != "" {
		cfg.Host = *host
	}
	if *retries >= 0 {
		cfg.Retries = *retries
	}
	if flags.NArg() != 1 {
		return errors.New("usage: notify [-host HOST] [-retries N] MESSAGE")
	}
	return sender.New(cfg, transport).Send(flags.Arg(0))
}
