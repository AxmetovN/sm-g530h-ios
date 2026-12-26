/* void kp(fmt, a, b): Darwin arm64 passes variadic arguments on the stack. */
	.text
	.global kp
kp:
	sub	sp, sp, #32
	stp	x1, x2, [sp]
	stp	x29, x30, [sp, #16]
	bl	printf
	ldp	x29, x30, [sp, #16]
	add	sp, sp, #32
	ret
