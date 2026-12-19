package main

import "testing"

func TestGreet(t *testing.T) {
	if got, err := greet(" Ada "); err != nil || got != "Hello Ada" {
		t.Fatal("unexpected greeting")
	}
}

func TestMissingName(t *testing.T) {
	if _, err := greet(" "); err == nil {
		t.Fatal("empty name accepted")
	}
}
