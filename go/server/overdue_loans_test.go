// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// GET /loans?clientId= returns every loan the client has. These are the shapes
// Fineract gives a loan in each state.
const clientLoans = `{"totalFilteredRecords":5,"pageItems":[
 {"id":11,"accountNo":"000000011","loanProductName":"Small Business Loan","inArrears":true,
  "status":{"value":"Active"},
  "summary":{"totalOverdue":125.5,"principalOutstanding":900,"currency":{"code":"MXN"}}},
 {"id":12,"accountNo":"000000012","loanProductName":"Small Business Loan","inArrears":false,
  "status":{"value":"Active"},
  "summary":{"totalOverdue":0,"principalOutstanding":1000,"currency":{"code":"MXN"}}},
 {"id":13,"accountNo":"000000013","loanProductName":"Small Business Loan","inArrears":false,
  "status":{"value":"Submitted and pending approval"}},
 {"id":14,"accountNo":"000000014","loanProductName":"Small Business Loan","inArrears":false,
  "status":{"value":"Closed (obligations met)"},
  "summary":{"totalOverdue":0,"principalOutstanding":0,"currency":{"code":"MXN"}}},
 {"id":15,"accountNo":"000000015","loanProductName":"Agriculture Loan","inArrears":false,
  "status":{"value":"Active"},
  "summary":{"totalOverdue":40,"principalOutstanding":300,"currency":{"code":"MXN"}}}
]}`

// overdueLoan mirrors one entry of the tool's overdueLoans list.
type overdueLoan struct {
	LoanID               int64   `json:"loanId"`
	AccountNo            string  `json:"accountNo"`
	ProductName          string  `json:"productName"`
	Status               string  `json:"status"`
	TotalOverdue         float64 `json:"totalOverdue"`
	PrincipalOutstanding float64 `json:"principalOutstanding"`
	Currency             string  `json:"currency"`
}

func callOverdueLoans(t *testing.T, args map[string]any, status int, body string) (*mcp.CallToolResult, []string) {
	t.Helper()
	var mu sync.Mutex
	var uris []string
	bank := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		uris = append(uris, r.Method+" "+r.URL.RequestURI())
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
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
	init.Params.ClientInfo = mcp.Implementation{Name: "overdue-loans-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}
	result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
		Name: "get_overdue_loans", Arguments: args,
	}})
	if err != nil {
		t.Fatal(err)
	}
	if len(result.Content) != 1 {
		t.Fatalf("unexpected MCP result: %+v", result)
	}
	mu.Lock()
	defer mu.Unlock()
	return result, append([]string(nil), uris...)
}

func resultText(t *testing.T, result *mcp.CallToolResult) string {
	t.Helper()
	message, ok := result.Content[0].(mcp.TextContent)
	if !ok {
		t.Fatalf("unexpected MCP content: %+v", result.Content[0])
	}
	return message.Text
}

func overdueLoansIn(t *testing.T, text string) []overdueLoan {
	t.Helper()
	_, payload, found := strings.Cut(text, "Result: ")
	if !found {
		t.Fatalf("no result in %q", text)
	}
	var got struct {
		OverdueLoans []overdueLoan `json:"overdueLoans"`
		Count        int           `json:"count"`
	}
	if err := json.Unmarshal([]byte(payload), &got); err != nil {
		t.Fatalf("result is not JSON: %v\n%s", err, payload)
	}
	if got.Count != len(got.OverdueLoans) {
		t.Errorf("count %d, but %d loans listed", got.Count, len(got.OverdueLoans))
	}
	return got.OverdueLoans
}

func TestGetOverdueLoansKeepsOnlyLoansInArrears(t *testing.T) {
	result, uris := callOverdueLoans(t, map[string]any{"clientId": float64(42)}, http.StatusOK, clientLoans)

	if len(uris) != 1 || uris[0] != "GET /loans?clientId=42" {
		t.Errorf("requests %v, want one GET /loans?clientId=42", uris)
	}
	text := resultText(t, result)
	if result.IsError || !strings.HasPrefix(text, "SUCCESS:") {
		t.Fatalf("unexpected MCP result: %s", text)
	}
	got := overdueLoansIn(t, text)
	want := []overdueLoan{
		{LoanID: 11, AccountNo: "000000011", ProductName: "Small Business Loan", Status: "Active",
			TotalOverdue: 125.5, PrincipalOutstanding: 900, Currency: "MXN"},
		{LoanID: 15, AccountNo: "000000015", ProductName: "Agriculture Loan", Status: "Active",
			TotalOverdue: 40, PrincipalOutstanding: 300, Currency: "MXN"},
	}
	if len(got) != len(want) {
		t.Fatalf("overdue loans %+v, want %+v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("loan %d = %+v, want %+v", i, got[i], want[i])
		}
	}
}

func TestGetOverdueLoansWithNothingOverdueReturnsAnEmptyList(t *testing.T) {
	onTime := `{"totalFilteredRecords":1,"pageItems":[{"id":12,"inArrears":false,"status":{"value":"Active"},
	 "summary":{"totalOverdue":0,"principalOutstanding":1000,"currency":{"code":"MXN"}}}]}`
	result, _ := callOverdueLoans(t, map[string]any{"clientId": float64(42)}, http.StatusOK, onTime)

	text := resultText(t, result)
	if result.IsError {
		t.Fatalf("unexpected MCP error: %s", text)
	}
	if got := overdueLoansIn(t, text); len(got) != 0 {
		t.Errorf("overdue loans %+v, want none", got)
	}
}

func TestGetOverdueLoansReportsAFineractError(t *testing.T) {
	result, _ := callOverdueLoans(t, map[string]any{"clientId": float64(42)}, http.StatusNotFound,
		`{"developerMessage":"Client with identifier 42 does not exist"}`)

	if text := resultText(t, result); !result.IsError || !strings.Contains(text, "does not exist") {
		t.Fatalf("want an MCP error carrying Fineract's message, got isError=%v %q", result.IsError, text)
	}
}

func TestGetOverdueLoansSendsLargeClientIDsInPlainDigits(t *testing.T) {
	_, uris := callOverdueLoans(t, map[string]any{"clientId": float64(1000000)}, http.StatusOK, `{}`)

	if len(uris) != 1 || uris[0] != "GET /loans?clientId=1000000" {
		t.Errorf("requests %v, want one GET /loans?clientId=1000000", uris)
	}
}

func TestGetOverdueLoansRejectsAnInvalidClientID(t *testing.T) {
	for _, id := range []any{float64(0), float64(-3), float64(2.5), "abc"} {
		result, uris := callOverdueLoans(t, map[string]any{"clientId": id}, http.StatusOK, clientLoans)
		if !result.IsError || len(uris) != 0 {
			t.Errorf("clientId %v: isError=%v, requests %v; want an error and no request", id, result.IsError, uris)
		}
	}
}
