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
	if strings.IndexByte(name, 0) >= 0 {
		return "", errors.New("name contains a null byte")
	}
	return "Hello " + name, nil
}

func main() {
	lambda.Start(greet)
}
