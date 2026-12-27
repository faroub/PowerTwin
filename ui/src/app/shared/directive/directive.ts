import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { AutofillDirective } from "./autofill";
import { VarDirective } from "./ngvar";

@NgModule({
    imports: [CommonModule],
    declarations: [VarDirective, AutofillDirective],
    exports: [VarDirective, AutofillDirective],
    providers: [VarDirective, AutofillDirective],
})
export class DirectiveModule {}
