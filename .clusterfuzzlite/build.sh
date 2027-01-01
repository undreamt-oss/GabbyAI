#!/bin/bash -eu

mkdir -p "$GOPATH/src/github.com/undreamt-oss"
ln -s "$SRC/gabby" "$GOPATH/src/github.com/undreamt-oss/gabby"
compile_go_fuzzer github.com/undreamt-oss/gabby/sdks/go FuzzDecodeError gabby_decode_error fuzz
