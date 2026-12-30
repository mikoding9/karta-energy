# Not an image to build. It pins the tools that CI runs as containers, in a form Dependabot reads.

# Finds known security holes: .github/workflows/scan.yml.
FROM anchore/grype:v0.124.0@sha256:4a04a5aa499cf7b31034a7a64adc098d642ab35b76535db878503dfacf8e9a77 AS grype

# Lists what is in an image (SBOM): .github/workflows/release.yml.
FROM anchore/syft:v1.58.0@sha256:1be4f32a53fdf0e20751603b88a26853044648089a017cc5cad7f5778a9fda03 AS syft
