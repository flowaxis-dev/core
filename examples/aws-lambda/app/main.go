package main

import (
	"errors"
	"strings"

	"github.com/aws/aws-lambda-go/lambda"
)

func greet(name string) (string, error) {
	name = strings.TrimSpace(name)
	if name == "" {
		return "", errors.New("name is required")
	}
	return "Hello " + name, nil
}

func main() {
	lambda.Start(greet)
}
