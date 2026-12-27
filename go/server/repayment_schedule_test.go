// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// Fineract only accepts POST on loans/{id}/schedule (it recalculates or changes the
// schedule), so a GET there is answered with 405. The schedule is read from the loan
// with its repaymentSchedule association instead.
func TestGetRepaymentScheduleReadsTheLoansScheduleAssociation(t *testing.T) {
	loan := `{"id":9,"repaymentSchedule":{"periods":[{"period":1,"dueDate":[2027,1,14],"totalDueForPeriod":100}]}}`
	var calls atomic.Int32
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.Method != http.MethodGet || r.URL.RequestURI() != "/loans/9?associations=repaymentSchedule" {
			t.Errorf("unexpected request: %s %s", r.Method, r.URL.RequestURI())
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(loan)); err != nil {
			t.Error(fmt.Errorf("write loan response: %w", err))
		}
	}))
	defer bank.Close()

	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(fmt.Errorf("create MCP client: %w", err))
	}
	defer func() {
		if err := local.Close(); err != nil {
			t.Error(fmt.Errorf("close MCP client: %w", err))
		}
	}()

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "repayment-schedule-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(fmt.Errorf("initialize MCP client: %w", err))
	}

	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "get_repayment_schedule", Arguments: map[string]any{"loanId": 9},
	}})
	if err != nil {
		t.Fatal(fmt.Errorf("call get_repayment_schedule: %w", err))
	}
	if calls.Load() != 1 {
		t.Errorf("sent %d requests, want 1", calls.Load())
	}
	if result.IsError || len(result.Content) != 1 {
		t.Fatalf("unexpected MCP result: %+v", result)
	}
	message, ok := result.Content[0].(mcp.TextContent)
	if !ok || !strings.Contains(message.Text, loan) {
		t.Fatalf("unexpected MCP message: %+v", result.Content[0])
	}
}
