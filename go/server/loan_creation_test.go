// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"reflect"
	"slices"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

func loanTestClient(t *testing.T, handler http.HandlerFunc) *client.Client {
	t.Helper()
	bank := httptest.NewServer(handler)
	t.Cleanup(bank.Close)
	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: bank.URL, HTTP: bank.Client()})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := local.Close(); err != nil {
			t.Errorf("close loan test client: %v", err)
		}
	})
	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "loan-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}
	return local
}

func writeLoanResponse(t *testing.T, w http.ResponseWriter, r *http.Request, body string) {
	t.Helper()
	if _, err := w.Write([]byte(body)); err != nil {
		t.Errorf("write mock response for %s %s: %v", r.Method, r.URL.Path, err)
	}
}

func loanTemplate(field string, value any) string {
	template := map[string]any{
		"productId":     17,
		"termFrequency": 6, "termPeriodFrequencyType": map[string]int{"id": 1},
		"numberOfRepayments": 3, "repaymentEvery": 2, "repaymentFrequencyType": map[string]int{"id": 1},
		"interestRatePerPeriod": 0, "interestType": map[string]int{"id": 0},
		"interestCalculationPeriodType": map[string]int{"id": 1}, "amortizationType": map[string]int{"id": 0},
		"transactionProcessingStrategyCode": "principal-interest-penalties-fees-order-strategy",
	}
	template[field] = value
	data, err := json.Marshal(template)
	if err != nil {
		panic(err)
	}
	return string(data)
}

func TestLoanApplicationSchemas(t *testing.T) {
	local := loanTestClient(t, func(http.ResponseWriter, *http.Request) {
		t.Error("tool discovery should not call Fineract")
	})
	list, err := local.ListTools(t.Context(), mcp.ListToolsRequest{})
	if err != nil {
		t.Fatal(err)
	}
	owners := map[string]string{"create_loan": "clientId", "create_group_loan": "groupId"}
	for _, tool := range list.Tools {
		owner, ok := owners[tool.Name]
		if !ok {
			continue
		}
		delete(owners, tool.Name)
		required := []string{owner, "productId", "principal", "submittedOnDate"}
		slices.Sort(required)
		slices.Sort(tool.InputSchema.Required)
		if !slices.Equal(tool.InputSchema.Required, required) {
			t.Errorf("%s required fields = %v, want %v", tool.Name, tool.InputSchema.Required, required)
		}
		for _, key := range []string{"expectedDisbursementDate", "dateFormat", "locale", "loanTermFrequency",
			"loanTermFrequencyType", "repaymentEvery", "repaymentFrequencyType", "amortizationType",
			"interestType", "interestCalculationPeriodType", "transactionProcessingStrategyId"} {
			if _, ok := tool.InputSchema.Properties[key]; !ok {
				t.Errorf("%s is missing %s", tool.Name, key)
			}
		}
	}
	if len(owners) != 0 {
		t.Errorf("missing tools: %v", owners)
	}
}

func TestLoanApplicationProductTerms(t *testing.T) {
	for _, tc := range []struct {
		tool, kind, owner string
		wantRate          float64
	}{
		{"create_loan", "individual", "clientId", 0},
		{"create_group_loan", "group", "groupId", 1.25},
	} {
		t.Run(tc.tool, func(t *testing.T) {
			var calls atomic.Int32
			local := loanTestClient(t, func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				switch calls.Add(1) {
				case 1:
					query := url.Values{"templateType": {tc.kind}, tc.owner: {"42"}, "productId": {"17"}}
					if r.Method != "GET" || r.URL.Path != "/loans/template" || !reflect.DeepEqual(r.URL.Query(), query) {
						t.Errorf("unexpected template request: %s %s", r.Method, r.URL)
						w.WriteHeader(http.StatusBadRequest)
						return
					}
					writeLoanResponse(t, w, r, loanTemplate("interestRatePerPeriod", tc.wantRate))
				case 2:
					if r.Method != "POST" || r.URL.RequestURI() != "/loans" {
						t.Errorf("unexpected application request: %s %s", r.Method, r.URL)
					}
					var got map[string]any
					if err := json.NewDecoder(r.Body).Decode(&got); err != nil {
						t.Error(err)
					}
					want := map[string]any{
						tc.owner: 42.0, "loanType": tc.kind, "productId": 17.0, "principal": 125.75,
						"submittedOnDate": "2026-12-10", "expectedDisbursementDate": "2026-12-11",
						"dateFormat": "yyyy-MM-dd", "locale": "en",
						"loanTermFrequency": 6.0, "loanTermFrequencyType": 1.0,
						"numberOfRepayments": 3.0, "repaymentEvery": 2.0, "repaymentFrequencyType": 1.0,
						"interestRatePerPeriod": tc.wantRate, "interestType": 0.0,
						"interestCalculationPeriodType": 1.0, "amortizationType": 0.0,
						"transactionProcessingStrategyCode": "principal-interest-penalties-fees-order-strategy",
					}
					if !reflect.DeepEqual(got, want) {
						t.Errorf("application = %#v, want %#v", got, want)
					}
					writeLoanResponse(t, w, r, `{"resourceId":91}`)
				default:
					t.Error("unexpected extra request")
				}
			})
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
				Name: tc.tool, Arguments: map[string]any{tc.owner: 42, "productId": 17, "principal": 125.75,
					"submittedOnDate": "2026-12-10", "expectedDisbursementDate": "2026-12-11"},
			}})
			if err != nil || result.IsError || calls.Load() != 2 || !strings.Contains(result.Content[0].(mcp.TextContent).Text, `"resourceId":91`) {
				t.Fatalf("requests = %d, result = %+v, error = %v", calls.Load(), result, err)
			}
		})
	}
}

func TestLoanApplicationErrors(t *testing.T) {
	for _, tc := range []struct {
		name         string
		status       int
		template     string
		wantRequests int32
		wantError    string
	}{
		{"lookup fails", 404, `{}`, 1, "404"},
		{"wrong product", 200, loanTemplate("productId", 18), 1, "requested product"},
		{"invalid JSON", 200, `{`, 1, "invalid loan template: unexpected end of JSON input"},
		{"missing interest rate", 200, loanTemplate("interestRatePerPeriod", nil), 1, "interestRatePerPeriod"},
		{"out-of-range interest rate", 200, loanTemplate("interestRatePerPeriod", json.Number("1e999")), 1, "value out of range"},
		{"negative interest rate", 200, loanTemplate("interestRatePerPeriod", -1), 1, "interestRatePerPeriod must not be negative"},
		{"missing option ID", 200, loanTemplate("interestType", map[string]int{}), 1, "interestType"},
		{"empty strategy", 200, loanTemplate("transactionProcessingStrategyCode", " "), 1, "transactionProcessingStrategyCode"},
		{"empty schedule", 200, loanTemplate("repaymentEvery", 0), 1, "repayment schedule"},
		{"floating rate", 200, loanTemplate("isLoanProductLinkedToFloatingRate", true), 1, "floating-rate"},
		{"application rejected", 200, loanTemplate("interestRatePerPeriod", 0), 2, "outside product limits"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls atomic.Int32
			local := loanTestClient(t, func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				w.Header().Set("Content-Type", "application/json")
				if r.Method == "GET" {
					w.WriteHeader(tc.status)
					writeLoanResponse(t, w, r, tc.template)
					return
				}
				if tc.wantRequests != 2 {
					t.Errorf("unexpected write: %s %s", r.Method, r.URL)
				}
				w.WriteHeader(http.StatusBadRequest)
				writeLoanResponse(t, w, r, `{"developerMessage":"outside product limits"}`)
			})
			result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{
				Name: "create_group_loan", Arguments: map[string]any{"groupId": 42, "productId": 17, "principal": 125,
					"submittedOnDate": "2026-12-10", "expectedDisbursementDate": "2026-12-11"},
			}})
			if err != nil || !result.IsError || calls.Load() != tc.wantRequests || !strings.Contains(result.Content[0].(mcp.TextContent).Text, tc.wantError) {
				t.Fatalf("requests = %d, result = %+v, error = %v", calls.Load(), result, err)
			}
		})
	}
}

func TestLoanApplicationLegacyArguments(t *testing.T) {
	for _, tc := range []struct{ tool, owner string }{
		{"create_loan", "clientId"}, {"create_group_loan", "groupId"},
	} {
		t.Run(tc.tool, func(t *testing.T) {
			var posts atomic.Int32
			local := loanTestClient(t, func(w http.ResponseWriter, r *http.Request) {
				if r.Method == "GET" {
					writeLoanResponse(t, w, r, loanTemplate("interestRatePerPeriod", 0))
					return
				}
				posts.Add(1)
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Error(err)
				}
				if _, ok := body["transactionProcessingStrategyId"]; ok ||
					body["transactionProcessingStrategyCode"] != "principal-interest-penalties-fees-order-strategy" ||
					body["expectedDisbursementDate"] != "10 December 2026" || body["dateFormat"] != "dd MMMM yyyy" {
					t.Errorf("unexpected legacy application: %v", body)
				}
				writeLoanResponse(t, w, r, `{"resourceId":91}`)
			})
			args := map[string]any{
				tc.owner: 42, "productId": 17, "principal": 125, "submittedOnDate": "10 December 2026",
				"dateFormat": "dd MMMM yyyy", "locale": "en", "transactionProcessingStrategyId": 1,
				"loanTermFrequency": 6, "loanTermFrequencyType": 1, "repaymentEvery": 2,
				"repaymentFrequencyType": 1, "amortizationType": 0, "interestType": 0, "interestCalculationPeriodType": 1,
			}
			req := mcp.CallToolRequest{Params: mcp.CallToolParams{Name: tc.tool, Arguments: args}}
			result, err := local.CallTool(t.Context(), req)
			if err != nil || result.IsError || posts.Load() != 1 {
				t.Fatalf("legacy request: result = %+v, error = %v", result, err)
			}
			args["repaymentEvery"] = 1
			result, err = local.CallTool(t.Context(), req)
			if err != nil || !result.IsError || posts.Load() != 1 || !strings.Contains(result.Content[0].(mcp.TextContent).Text, "repaymentEvery") {
				t.Fatalf("conflicting request: result = %+v, error = %v", result, err)
			}
		})
	}
}

func TestLoanApplicationInvalidInput(t *testing.T) {
	local := loanTestClient(t, func(http.ResponseWriter, *http.Request) {
		t.Error("invalid input should not reach Fineract")
	})
	for field, value := range map[string]any{"clientId": 0, "productId": 1.5, "principal": -1,
		"submittedOnDate": " ", "expectedDisbursementDate": "", "locale": nil, "dateFormat": 123} {
		args := map[string]any{"clientId": 42, "productId": 17, "principal": 125, "submittedOnDate": "2026-12-10"}
		args[field] = value
		result, err := local.CallTool(t.Context(), mcp.CallToolRequest{Params: mcp.CallToolParams{Name: "create_loan", Arguments: args}})
		if err != nil || !result.IsError || !strings.Contains(result.Content[0].(mcp.TextContent).Text, field) {
			t.Errorf("%s: result = %+v, error = %v", field, result, err)
		}
	}
}
