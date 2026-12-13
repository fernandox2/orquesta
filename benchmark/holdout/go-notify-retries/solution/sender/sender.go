package sender

import (
	"errors"

	"example.invalid/notify/config"
)

type Transport func(host, message string) error

type Sender struct {
	cfg       config.Config
	transport Transport
}

func New(cfg config.Config, transport Transport) *Sender {
	return &Sender{cfg: cfg, transport: transport}
}

func (s *Sender) Send(message string) error {
	if s.cfg.Host == "" {
		return errors.New("no host configured")
	}
	var err error
	for attempt := 0; attempt <= s.cfg.Retries; attempt++ {
		if err = s.transport(s.cfg.Host, message); err == nil {
			return nil
		}
	}
	return err
}
