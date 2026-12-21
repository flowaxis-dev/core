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

func TestNullByte(t *testing.T) {
	if _, err := greet("Ada\x00Lovelace"); err == nil {
		t.Fatal("null byte accepted")
	}
}

func TestUnicodeName(t *testing.T) {
	if got, err := greet("  João  "); err != nil || got != "Hello João" {
		t.Fatal("valid Unicode name rejected")
	}
}
