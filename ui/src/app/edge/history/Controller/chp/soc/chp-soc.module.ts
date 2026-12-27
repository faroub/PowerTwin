import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { FlatComponent } from "./flat/flat";

@NgModule({
    imports: [CommonModule, SharedModule],
    declarations: [FlatComponent],
    exports: [FlatComponent],
})
export class ChpSoc {}
