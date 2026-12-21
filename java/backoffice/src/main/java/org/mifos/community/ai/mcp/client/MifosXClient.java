/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements. See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership. The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing,
 * software distributed under the License is distributed on an
 * "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 * KIND, either express or implied. See the License for the
 * specific language governing permissions and limitations
 * under the License.
 */
package org.mifos.community.ai.mcp.client;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.MediaType;
import org.eclipse.microprofile.config.Config;
import org.eclipse.microprofile.config.ConfigProvider;
import org.eclipse.microprofile.rest.client.annotation.ClientHeaderParam;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
import org.mifos.community.ai.mcp.SearchParameters;


@RegisterRestClient(configKey = "mifosx")
@ClientHeaderParam(name = "Authorization", value = "{getAuthorizationHeader}")
@ClientHeaderParam(name = "fineract-platform-tenantid", value = "{getTenantHeader}")
public interface MifosXClient {
    
    final Config config = ConfigProvider.getConfig();
    
    default String getAuthorizationHeader() {      
      final String apiKey = config.getConfigValue("mifos.basic.token").getValue();
      return "Basic " + apiKey;
    }
    
    default String getTenantHeader() {
      final String tenant = config.getConfigValue("mifos.tenantid").getValue();
      return tenant;
    }
    
    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v2/clients/search")
    JsonNode searchClient(String searchRequest);
    
    @GET
    @Path("/fineract-provider/api/v1/search")
    JsonNode getClientByAccount(@BeanParam SearchParameters filterParams);
        
    @GET
    @Path("/fineract-provider/api/v1/clients/{clientId}")
    JsonNode getClientDetailsById(Integer clientId);

    @GET
    @Path("/fineract-provider/api/v1/clients/{clientId}/accounts")
    JsonNode listClientAccounts(Integer clientId);
    
    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/clients")
    JsonNode createClient(String client);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/clients/{clientId}")
    JsonNode activateClient(@PathParam("clientId") Integer clientId,
                            @QueryParam("command") String command,
                            String activateClient);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v2/clients/search")
    JsonNode listClients(String searchText);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/client/{clientId}/addresses")
    JsonNode addAddress(@PathParam("clientId") Integer clientId,
                        @QueryParam("type") Integer type,
                        String address);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/clients/{clientId}/familymembers")
    JsonNode addFamilyMember(Integer clientId, String familyMember);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsproducts")
    JsonNode createSavingsProduct(String savingsProduct);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsproducts")
    JsonNode getSavingsProducts();

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts/template")
    JsonNode getTemplateSavingsAccount(@QueryParam("clientId") Integer clientId,
                                       @QueryParam("productId") Integer productId);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts")
    JsonNode newSavingAccountApplication(String newSavingAccountApplication);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts")
    JsonNode getSavingsAccountByExternalId(@QueryParam("externalId") String externalId);
    
     // --- Savings Account Details ---
    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts/{accountId}")
    JsonNode getSavingsAccountDetails(@PathParam("accountId") Integer savingsId);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts/{accountId}")
    JsonNode approveSavingsAccount(@PathParam("accountId") Integer accountId,
                                   @QueryParam("command") String command,
                                   String approveSavingsAccount);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/savingsaccounts/{accountNumber}")
    JsonNode activateSavingsAccount(@PathParam("accountNumber") Integer accountNumber,
                                   @QueryParam("command") String command,
                                   String activateSavingsAccount);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/savingsaccounts/{clientId}/transactions/template")
    JsonNode getSavingsTransactionTemplate(@PathParam("clientId") Integer clientId);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/savingsaccounts/{clientId}/transactions")
    JsonNode newSavingsTransaction(@PathParam("clientId") Integer clientId,
                                   @QueryParam("command") String command,
                                   String SavingsTransaction);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loanproducts/template")
    JsonNode getLoanProductTemplate();

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loanproducts")
    JsonNode createLoanProduct(String loanProduct);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/template")
    JsonNode getLoanProductApplicationTemplate(@QueryParam("activeOnly") String activeOnly,
                                               @QueryParam("staffInSelectedOfficeOnly") String staffInSelectedOfficeOnly,
                                               @QueryParam("productId") Integer productId,
                                               @QueryParam("clientId") Integer clientId,
                                               @QueryParam("templateType") String templateType);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans")
    JsonNode newLoanAccountApplication(String newLoanAccountApplication);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{accountNo}/template")
    JsonNode getLoanApprovalTemplate(@PathParam("accountNo") Integer accountNo,
                                     @QueryParam("templateType") String templateType);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{accountNo}")
    JsonNode approveLoanAccount(@PathParam("accountNo") Integer accountNo,
                                @QueryParam("command") String command,
                                String approveLoanAccount);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{accountNo}/transactions/template")
    JsonNode getDisburseLoanAccount(@PathParam("accountNo") Integer accountNo,
                                    @QueryParam("command") String command);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{accountNo}")
    JsonNode disburseLoanAccount(@PathParam("accountNo") Integer accountNo,
                                 @QueryParam("command") String command,
                                 String disburseLoanAccount);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans")
    JsonNode findLoansByAccountNo(@QueryParam("accountNo") String accountNo);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{loanId}/transactions/template")
    JsonNode getLoanRepaymentTemplate(@PathParam("loanId") Long loanId,
                                      @QueryParam("command") String command);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/loans/{loanId}/transactions")
    JsonNode loanRepayment(@PathParam("loanId") Long loanId,
                           @QueryParam("command") String command,
                           String loanRepayment);
    
    // --- Loan Account Details & History ---
    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/loans/{accountNo}")
    JsonNode getLoanAccountDetails(@PathParam("accountNo") Integer loanId);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/loans/{accountNo}/transactions")
    JsonNode getLoanTransactions(@PathParam("accountNo") Integer loanId);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/accounttransfers")
    JsonNode transferFunds(String transferFunds);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/currencies")
    JsonNode getCurrencies();

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/codes")
    JsonNode getCodes();

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/codes/{codeId}")
    JsonNode getCodeById(@PathParam("codeId") Integer codeId);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/codes/{codeId}/codevalues")
    JsonNode getCodeValues(@PathParam("codeId") Integer codeId);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/datatables")
    JsonNode getDatatables();

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/charges")
    JsonNode getCharges();

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/charges/{chargeId}")
    JsonNode getChargeById(@PathParam("chargeId") Integer chargeId);

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/charges")
    JsonNode createCharge(String charge);

    @PUT
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    @Path("fineract-provider/api/v1/charges/{chargeId}")
    JsonNode updateCharge(@PathParam("chargeId") Integer chargeId, String charge);
    
    // --- Organizational Context (Staff & Offices) ---
    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/staff")
    JsonNode listStaff(@QueryParam("officeId") Integer officeId);

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    @Path("/fineract-provider/api/v1/offices")
    JsonNode listOffices();
}