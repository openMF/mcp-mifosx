// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// callDocumentTool calls a tool on an in-process server that uses the given bank.
func callDocumentTool(t *testing.T, bank *httptest.Server, tool string, args map[string]any) *mcp.CallToolResult {
	t.Helper()
	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatalf("create MCP client: %v", err)
	}
	t.Cleanup(func() {
		if err := local.Close(); err != nil {
			t.Errorf("close MCP client: %v", err)
		}
	})

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "document-update-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatalf("initialize MCP client: %v", err)
	}
	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: tool, Arguments: args}})
	if err != nil {
		t.Fatalf("call %s: %v", tool, err)
	}
	return result
}

// Fineract replaces the stored file with any file part it receives, so an update of
// the name or description must not carry one, and must not change the other field.
func TestUpdateDocumentKeepsTheStoredFile(t *testing.T) {
	for _, tc := range []struct {
		name, tool, owner, path string
		change                  map[string]string
	}{
		{"client description", "update_client_document", "clientId", "/clients/7/documents/3", map[string]string{"description": "checked"}},
		{"loan name", "update_loan_document", "loanId", "/loans/7/documents/3", map[string]string{"name": "Signed agreement"}},
		{"savings name and description", "update_savings_document", "savingsId", "/savings/7/documents/3", map[string]string{"name": "Mandate.pdf", "description": "checked"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			args := map[string]any{tc.owner: "7", "documentId": "3"}
			want := map[string][]string{}
			for field, value := range tc.change {
				args[field] = value
				want[field] = []string{value}
			}

			var calls atomic.Int32
			bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if r.Method != http.MethodPut || r.URL.Path != tc.path {
					t.Errorf("unexpected request: %s %s", r.Method, r.URL.Path)
				}
				if err := r.ParseMultipartForm(1 << 20); err != nil {
					t.Errorf("parse multipart form: %v", err)
					return
				}
				if len(r.MultipartForm.File) != 0 {
					t.Errorf("update sent a file, which would replace the stored one: %v", r.MultipartForm.File)
				}
				if !reflect.DeepEqual(r.MultipartForm.Value, want) {
					t.Errorf("sent fields %v, want %v", r.MultipartForm.Value, want)
				}
				if _, err := w.Write([]byte(`{"resourceId":3}`)); err != nil {
					t.Errorf("write document response: %v", err)
				}
			}))
			defer bank.Close()

			if result := callDocumentTool(t, bank, tc.tool, args); result.IsError {
				t.Errorf("unexpected MCP result: %+v", result)
			}
			if calls.Load() != 1 {
				t.Errorf("sent %d requests, want 1", calls.Load())
			}
		})
	}
}

func TestUpdateDocumentWithNothingToChangeSendsNoRequest(t *testing.T) {
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
	defer bank.Close()

	result := callDocumentTool(t, bank, "update_client_document", map[string]any{"clientId": "7", "documentId": "3"})
	if !result.IsError {
		t.Errorf("unexpected MCP result: %+v", result)
	}
	if calls.Load() != 0 {
		t.Errorf("sent %d requests, want 0", calls.Load())
	}
}
