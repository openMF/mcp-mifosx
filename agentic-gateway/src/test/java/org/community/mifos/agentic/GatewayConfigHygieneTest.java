package org.community.mifos.agentic;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.community.mifos.agentic.security.GatewaySecurityProperties;
import org.community.mifos.agentic.security.UpstreamConfigValidator;
import org.junit.jupiter.api.Test;

class GatewayConfigHygieneTest {

    private static final String STRONG_KEY = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4";

    @Test
    void rejectsEmptyApiKeys() {
        GatewaySecurityProperties props = new GatewaySecurityProperties();
        assertThrows(IllegalStateException.class, props::validatedApiKeys);
    }

    @Test
    void rejectsShortOrPlaceholderApiKeys() {
        GatewaySecurityProperties props = new GatewaySecurityProperties();
        props.setApiKeys(List.of("short-key"));
        assertThrows(IllegalStateException.class, props::validatedApiKeys);

        props.setApiKeys(List.of("my-secret-key"));
        assertThrows(IllegalStateException.class, props::validatedApiKeys);

        assertTrue(GatewaySecurityProperties.isWeakSecret("change-me-in-prod"));
    }

    @Test
    void acceptsStrongApiKeys() {
        GatewaySecurityProperties props = new GatewaySecurityProperties();
        props.setApiKeys(List.of("  " + STRONG_KEY + "  "));
        assertEquals(List.of(STRONG_KEY), props.validatedApiKeys());
    }

    @Test
    void upstreamValidatorRejectsPlaceholderOrMissingConfig() {
        GatewaySecurityProperties props = new GatewaySecurityProperties();
        props.setValidateUpstreamConfig(true);

        var placeholderKey = new UpstreamConfigValidator(props, "my-secret-key", "http://localhost:4000");
        assertThrows(IllegalStateException.class, () -> invokeValidate(placeholderKey));

        var missingUrl = new UpstreamConfigValidator(props, STRONG_KEY, "");
        assertThrows(IllegalStateException.class, () -> invokeValidate(missingUrl));

        var badScheme = new UpstreamConfigValidator(props, STRONG_KEY, "ftp://localhost:4000");
        assertThrows(IllegalStateException.class, () -> invokeValidate(badScheme));

        var valid = new UpstreamConfigValidator(props, STRONG_KEY, "https://hermes.internal:4000");
        assertDoesNotThrow(() -> invokeValidate(valid));
    }

    private static void invokeValidate(UpstreamConfigValidator validator) {
        try {
            var m = UpstreamConfigValidator.class.getDeclaredMethod("validate");
            m.setAccessible(true);
            m.invoke(validator);
        } catch (java.lang.reflect.InvocationTargetException e) {
            if (e.getCause() instanceof RuntimeException re) {
                throw re;
            }
            throw new RuntimeException(e.getCause());
        } catch (ReflectiveOperationException e) {
            throw new RuntimeException(e);
        }
    }
}
