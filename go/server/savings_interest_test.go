// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

func TestCalculateAndPostInterest(t *testing.T) {
	tests := []struct {
		name   string
		status int
		body   string
	}{
		{"accepted", http.StatusOK, `{"resourceId":41}`},
		{"rejected", http.StatusBadRequest, `{"developerMessage":"Savings account is not active"}`},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if r.Method != http.MethodPost || r.URL.RequestURI() != "/savingsaccounts/41?command=postInterest" {
					t.Errorf("unexpected request: %s %s", r.Method, r.URL.RequestURI())
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.status)
				_, _ = w.Write([]byte(tc.body))
			}))
			defer bank.Close()

			srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
			local, err := client.NewInProcessClient(srv.MCPServer)
			if err != nil {
				t.Fatal(err)
			}
			defer local.Close()

			var init mcp.InitializeRequest
			init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
			init.Params.ClientInfo = mcp.Implementation{Name: "savings-interest-test", Version: "1"}
			if _, err := local.Initialize(t.Context(), init); err != nil {
				t.Fatal(err)
			}

			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
				Name: "calculate_and_post_interest", Arguments: map[string]any{"savingsId": 41},
			}})
			if err != nil {
				t.Fatal(err)
			}
			if calls.Load() != 1 {
				t.Errorf("sent %d requests, want 1", calls.Load())
			}
			wantError := tc.status >= 400
			if result.IsError != wantError || len(result.Content) != 1 {
				t.Fatalf("unexpected MCP result: %+v", result)
			}
			message, ok := result.Content[0].(mcp.TextContent)
			if !ok || !strings.Contains(message.Text, tc.body) || strings.HasPrefix(message.Text, "SUCCESS:") != !wantError {
				t.Fatalf("unexpected MCP message: %+v", result.Content[0])
			}
		})
	}
}
