# syntax=docker/dockerfile:1

# Versions are kept current by Dependabot (.github/dependabot.yml), which cannot follow
# `FROM image:${ARG}`: the Keycloak tag is written out on both FROM lines below, and
# the base image tags are pinned. SCOUTNET_PROVIDER_VERSION and SCOUTID_THEME_VERSION are
# bumped by .github/workflows/bump-components.yml, together with the SHA-256 of the jar (the
# download is verified below, so a replaced release asset fails the build); AZURE_IDENTITY_EXTENSIONS_VERSION by hand.
# SCOUTID_VERSION is the release of this image, set by build-image.yml; the provider serves it
# at /realms/<realm>/scoutid/version.
ARG AZURE_IDENTITY_EXTENSIONS_VERSION="1.2.5"
ARG SCOUTNET_PROVIDER_VERSION="1.2.0"
ARG SCOUTNET_PROVIDER_SHA256="d4a693decfc06255a7fdcbe45829ecce20397494cbe50c4197c09ca40e232abd"
ARG SCOUTID_THEME_VERSION="1.1.0"
ARG SCOUTID_THEME_SHA256="c0b1820ce900a84fb80c6910c91308f5b09ac96fffa5ef2baf344a52bfda80a9"
ARG SCOUTID_VERSION="dev"

# The rest of this file is based on multiple sources:
# - https://github.com/keycloak/keycloak/discussions/26267#discussioncomment-10824627
# - https://www.keycloak.org/server/containers#_writing_your_optimized_keycloak_containerfile


FROM registry.access.redhat.com/ubi9/ubi:9.6 AS ubi-micro-build
RUN mkdir -p /mnt/rootfs
RUN dnf install --installroot /mnt/rootfs curl jq --releasever 9 --setopt install_weak_deps=false --nodocs -y; dnf --installroot /mnt/rootfs clean all


FROM maven:3.9.16-eclipse-temurin-21 AS maven
ARG AZURE_IDENTITY_EXTENSIONS_VERSION
ARG SCOUTNET_PROVIDER_VERSION
ARG SCOUTNET_PROVIDER_SHA256
ARG SCOUTID_THEME_VERSION
ARG SCOUTID_THEME_SHA256

# Obtain the Azure Identity Providers JDBC PostgreSQL library
RUN mvn dependency:get -Dartifact=com.azure:azure-identity-extensions:${AZURE_IDENTITY_EXTENSIONS_VERSION}

# Now also get the IDP's dependencies
WORKDIR /root/.m2/repository/com/azure/azure-identity-extensions/${AZURE_IDENTITY_EXTENSIONS_VERSION}
RUN cp azure-identity-extensions-${AZURE_IDENTITY_EXTENSIONS_VERSION}.pom pom.xml
RUN mvn dependency:copy -Dartifact=com.azure:azure-identity-extensions:${AZURE_IDENTITY_EXTENSIONS_VERSION} -DoutputDirectory=/jar
RUN mvn dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=/jar

# Candidate jars (e2e/run.sh: PROVIDER_JAR, THEME_JAR) are placed in ./candidate as provider.jar and
# theme.jar; a jar that is not there is downloaded from the release as usual.
COPY candidate/ /candidate/

# Scoutnet Authenticator JAR
RUN cd /jar && if [ -f /candidate/provider.jar ]; then cp /candidate/provider.jar keycloak-scoutnet-authenticator.jar; \
    else f=keycloak-scoutnet-authenticator-${SCOUTNET_PROVIDER_VERSION}.jar \
      && curl -fLO https://github.com/Scouterna/scoutid-keycloak-provider/releases/download/v${SCOUTNET_PROVIDER_VERSION}/$f \
      && echo "${SCOUTNET_PROVIDER_SHA256}  $f" | sha256sum -c -; fi

# ScoutID Theme JAR
RUN cd /jar && if [ -f /candidate/theme.jar ]; then cp /candidate/theme.jar keycloak-theme-for-kc-all-other-versions.jar; \
    else f=keycloak-theme-for-kc-all-other-versions.jar \
      && curl -fLO https://github.com/Scouterna/scoutid-keycloak-theme/releases/download/v${SCOUTID_THEME_VERSION}/$f \
      && echo "${SCOUTID_THEME_SHA256}  $f" | sha256sum -c -; fi

FROM quay.io/keycloak/keycloak:26.8.4 AS builder

# Enable health and metrics support
ENV KC_HEALTH_ENABLED=true
ENV KC_METRICS_ENABLED=true
ENV KC_FEATURES=user-event-metrics
ENV KC_EVENT_METRICS_USER_ENABLED=true
ENV KC_DB=postgres

WORKDIR /opt/keycloak

# Copy the Azure Identity Provider
COPY --from=maven --chown=keycloak:keycloak --chmod=644 /jar/*.jar providers/

# Add custom provider JAR file to the providers directory
# ADD --chown=keycloak:keycloak --chmod=644 <MY_PROVIDER_JAR_URL> /opt/keycloak/providers/myprovider.jar

# Build an optimized Keycloak image
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.4
COPY --from=ubi-micro-build /mnt/rootfs /
COPY --from=builder /opt/keycloak/ /opt/keycloak/

COPY entrypoint.sh /opt/keycloak/custom_entrypoint.sh

# Last, so that a new version does not invalidate the layers above.
ARG SCOUTID_VERSION
ENV SCOUTID_VERSION=${SCOUTID_VERSION}

EXPOSE 8080

ENTRYPOINT ["/opt/keycloak/custom_entrypoint.sh"]
