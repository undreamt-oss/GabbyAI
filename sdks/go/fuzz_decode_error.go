//go:build fuzz

package gabby

import (
	"bytes"
	"io"
	"net/http"
)

func FuzzDecodeError(body []byte) int {
	response := &http.Response{
		StatusCode: http.StatusBadRequest,
		Status:     "400 Bad Request",
		Body:       io.NopCloser(bytes.NewReader(body)),
	}
	if err := decodeError(response, 1<<20); err == nil {
		return 1
	}
	return 0
}
