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
	return s.transport(s.cfg.Host, message)
}
