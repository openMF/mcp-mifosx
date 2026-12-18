// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

func TestLoanHistoryPagination(t *testing.T) {
	tests := []struct {
		name         string
		params       map[string]any
		query        string
		count        int
		firstID      int
		invalid      bool
		backendError bool
	}{
		{name: "omitted", count: 50, firstID: 1},
		{name: "first page", params: map[string]any{"page": 0, "size": 50}, query: "page=0&size=50", count: 50, firstID: 1},
		{name: "second page", params: map[string]any{"page": 1, "size": 50}, query: "page=1&size=50", count: 25, firstID: 51},
		{name: "negative page", params: map[string]any{"page": -1}, invalid: true},
		{name: "fractional page", params: map[string]any{"page": 0.5}, invalid: true},
		{name: "zero size", params: map[string]any{"size": 0}, invalid: true},
		{name: "negative size", params: map[string]any{"size": -1}, invalid: true},
		{name: "fractional size", params: map[string]any{"size": 1.5}, invalid: true},
		{name: "backend error", params: map[string]any{"page": 1, "size": 50}, query: "page=1&size=50", backendError: true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				t.Logf("outgoing request: %s %s", r.Method, r.URL.RequestURI())
				if r.Method != http.MethodGet || r.URL.Path != "/loans/41/transactions" || r.URL.RawQuery != tc.query {
					t.Errorf("unexpected request: %s %s; want query %q", r.Method, r.URL.RequestURI(), tc.query)
				}
				w.Header().Set("Content-Type", "application/json")
				if tc.backendError {
					http.Error(w, `{"developerMessage":"Loan not found"}`, http.StatusNotFound)
					return
				}
				page, size := 0, 50
				if value := r.URL.Query().Get("page"); value != "" {
					var err error
					page, err = strconv.Atoi(value)
					if err != nil {
						http.Error(w, "invalid page", http.StatusBadRequest)
						return
					}
				}
				if value := r.URL.Query().Get("size"); value != "" {
					var err error
					size, err = strconv.Atoi(value)
					if err != nil {
						http.Error(w, "invalid size", http.StatusBadRequest)
						return
					}
				}
				if page < 0 || size <= 0 {
					http.Error(w, "invalid pagination", http.StatusBadRequest)
					return
				}
				transactions := make([]map[string]int, 0)
				for i := page * size; i < min((page+1)*size, 75); i++ {
					transactions = append(transactions, map[string]int{"id": i + 1})
				}
				if err := json.NewEncoder(w).Encode(map[string]any{"content": transactions, "totalElements": 75, "number": page, "size": size}); err != nil {
					t.Error(err)
				}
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
			init.Params.ClientInfo = mcp.Implementation{Name: "loan-history-test", Version: "1"}
			if _, err := local.Initialize(t.Context(), init); err != nil {
				t.Fatal(err)
			}
			args := map[string]any{"loanId": 41}
			for key, value := range tc.params {
				args[key] = value
			}
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: "get_loan_history", Arguments: args}})
			if err != nil {
				t.Fatal(err)
			}
			wantCalls := int32(1)
			if tc.invalid {
				wantCalls = 0
			}
			if calls.Load() != wantCalls || result.IsError != (tc.invalid || tc.backendError) {
				t.Fatalf("calls=%d, result=%+v; want calls=%d, error=%t", calls.Load(), result, wantCalls, tc.invalid || tc.backendError)
			}
			if tc.invalid {
				return
			}
			if len(result.Content) != 1 {
				t.Fatalf("unexpected content: %+v", result.Content)
			}
			message, ok := result.Content[0].(mcp.TextContent)
			if !ok {
				t.Fatalf("unexpected content type: %T", result.Content[0])
			}
			if tc.backendError {
				if !strings.Contains(message.Text, "API Error 404") || !strings.Contains(message.Text, "Loan not found") {
					t.Fatalf("lost backend error: %s", message.Text)
				}
				return
			}
			_, payload, found := strings.Cut(message.Text, " Result: ")
			var response struct {
				Content       []struct{ ID int }
				TotalElements int
				Number        int
				Size          int
			}
			if !found || json.Unmarshal([]byte(payload), &response) != nil {
				t.Fatalf("invalid response: %s", message.Text)
			}
			if len(response.Content) != tc.count || response.TotalElements != 75 || response.Size != 50 || response.Number != (tc.firstID-1)/50 {
				t.Fatalf("unexpected page: %+v", response)
			}
			if response.Content[0].ID != tc.firstID {
				t.Errorf("first transaction=%d, want %d", response.Content[0].ID, tc.firstID)
			}
		})
	}
}
