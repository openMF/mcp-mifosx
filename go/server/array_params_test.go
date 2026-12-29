// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

type arraySchema struct {
	Type  string `json:"type"`
	Items struct {
		Type       string                     `json:"type"`
		Properties map[string]json.RawMessage `json:"properties"`
		Required   []string                   `json:"required"`
	} `json:"items"`
}

// fakeFineract records the path and the JSON body, if any, of each request it gets.
func fakeFineract(t *testing.T) (*httptest.Server, func() map[string]map[string]any) {
	var mu sync.Mutex
	got := map[string]map[string]any{}
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data, err := io.ReadAll(r.Body)
		if err != nil {
			t.Errorf("read body of %s: %v", r.URL.RequestURI(), err)
			http.Error(w, "cannot read body", http.StatusBadRequest)
			return
		}
		var body map[string]any
		if len(data) > 0 {
			if err := json.Unmarshal(data, &body); err != nil {
				t.Errorf("body of %s is not a JSON object: %s", r.URL.RequestURI(), data)
			}
		}
		mu.Lock()
		got[r.Method+" "+r.URL.RequestURI()] = body
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(`{"resourceId":1}`)); err != nil {
			t.Errorf("write response to %s: %v", r.URL.RequestURI(), err)
		}
	}))
	return bank, func() map[string]map[string]any {
		mu.Lock()
		defer mu.Unlock()
		copied := make(map[string]map[string]any, len(got))
		for request, body := range got {
			copied[request] = body
		}
		return copied
	}
}

func startClient(t *testing.T, bankURL string, bankClient *http.Client) *client.Client {
	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bankURL, HTTP: bankClient})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := local.Close(); err != nil {
			t.Errorf("close client: %v", err)
		}
	})
	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "array-params-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}
	return local
}

// checkItems fails unless the tool says that param is a list of itemType, with these required fields for objects.
func checkItems(t *testing.T, local *client.Client, toolName, param, itemType string, required ...string) {
	t.Helper()
	list, err := local.ListTools(t.Context(), mcp.ListToolsRequest{})
	if err != nil {
		t.Fatal(err)
	}
	for _, tool := range list.Tools {
		if tool.Name != toolName {
			continue
		}
		raw, err := json.Marshal(tool.InputSchema.Properties[param])
		if err != nil {
			t.Fatalf("marshal %s.%s schema: %v", toolName, param, err)
		}
		var schema arraySchema
		if err := json.Unmarshal(raw, &schema); err != nil {
			t.Fatalf("%s.%s schema is %s", toolName, param, raw)
		}
		if schema.Type != "array" || schema.Items.Type != itemType || !reflect.DeepEqual(schema.Items.Required, required) {
			t.Fatalf("%s.%s schema is %s, want an array of %s that require %v", toolName, param, raw, itemType, required)
		}
		for _, field := range required {
			if _, ok := schema.Items.Properties[field]; !ok {
				t.Fatalf("%s.%s items do not describe %s: %s", toolName, param, field, raw)
			}
		}
		return
	}
	t.Fatalf("tool %s is not listed", toolName)
}

func TestCreateJournalEntryAsksForListsOfLines(t *testing.T) {
	bank, got := fakeFineract(t)
	defer bank.Close()
	local := startClient(t, bank.URL, bank.Client())

	checkItems(t, local, "create_journal_entry", "credits", "object", "glAccountId", "amount")
	checkItems(t, local, "create_journal_entry", "debits", "object", "glAccountId", "amount")

	credits := []any{map[string]any{"glAccountId": 1, "amount": 780}}
	debits := []any{map[string]any{"glAccountId": 2, "amount": 500}, map[string]any{"glAccountId": 3, "amount": 280}}
	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "create_journal_entry", Arguments: map[string]any{
			"officeId": 1, "transactionDate": "2026-12-15", "currencyCode": "USD",
			"dateFormat": "yyyy-MM-dd", "locale": "en", "credits": credits, "debits": debits,
		},
	}})
	if err != nil || result.IsError {
		t.Fatalf("call failed: %v %+v", err, result)
	}
	body, ok := got()["POST /journalentries"]
	if !ok {
		t.Fatalf("Fineract got %v, want POST /journalentries", got())
	}
	wantCredits := []any{map[string]any{"glAccountId": 1.0, "amount": 780.0}}
	wantDebits := []any{map[string]any{"glAccountId": 2.0, "amount": 500.0}, map[string]any{"glAccountId": 3.0, "amount": 280.0}}
	if !reflect.DeepEqual(body["credits"], wantCredits) || !reflect.DeepEqual(body["debits"], wantDebits) {
		t.Fatalf("Fineract got credits %v and debits %v", body["credits"], body["debits"])
	}
}

func TestBulkMakeRepaymentsNativeAsksForRepaymentObjects(t *testing.T) {
	bank, got := fakeFineract(t)
	defer bank.Close()
	local := startClient(t, bank.URL, bank.Client())

	checkItems(t, local, "bulk_make_repayments_native", "repayments", "object", "loanId", "amount")

	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "bulk_make_repayments_native", Arguments: map[string]any{
			"repayments": []any{
				map[string]any{"loanId": 7, "amount": 25.5, "transactionDate": "2026-12-15"},
				map[string]any{"loanId": 8, "amount": 10},
			},
		},
	}})
	if err != nil || result.IsError {
		t.Fatalf("call failed: %v %+v", err, result)
	}
	requests := got()
	first, ok := requests["POST /loans/7/transactions?command=repayment"]
	if !ok || first["transactionAmount"] != "25.50" || first["transactionDate"] != "2026-12-15" {
		t.Fatalf("Fineract got %v", requests)
	}
	if _, ok := requests["POST /loans/8/transactions?command=repayment"]; !ok {
		t.Fatalf("Fineract got %v", requests)
	}
}

func TestBulkSearchClientsParallelAsksForSearchText(t *testing.T) {
	bank, got := fakeFineract(t)
	defer bank.Close()
	local := startClient(t, bank.URL, bank.Client())

	checkItems(t, local, "bulk_search_clients_parallel", "queries", "string")

	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "bulk_search_clients_parallel", Arguments: map[string]any{"queries": []any{"Trend Check", "Ana"}},
	}})
	if err != nil || result.IsError {
		t.Fatalf("call failed: %v %+v", err, result)
	}
	requests := got()
	for _, want := range []string{"GET /clients?displayName=Trend+Check", "GET /clients?displayName=Ana"} {
		if _, ok := requests[want]; !ok {
			t.Fatalf("Fineract got %v, want %s", requests, want)
		}
	}
}
